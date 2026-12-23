#!/usr/bin/env bash
# Shared helpers for the Arch AI Server installer stages.
# shellcheck shell=bash
#
# Every stage script sources this file, so each one can also be run standalone:
#   sudo bash scripts/02_system_deps.sh
#
# Environment understood by all stages:
#   DRY_RUN=1            print commands instead of running them
#   MOCK_GPU_TYPE        NVIDIA | AMD | CPU  (forces GPU vendor, fakes drivers)
#   GPU_OVERRIDE         NVIDIA | AMD | CPU  (force chosen GPU backend, real drivers)
#   AMD_BACKEND          vulkan | rocm       (AMD llama.cpp backend, default vulkan)
#   DASHBOARD_USER       Linux user that owns the stack (default: invoking user)
#   INSTALL_DIR          repo checkout location
#   ENV_FILE             dashboard env file (default: <INSTALL_DIR>/dashboard/.env)
#   TAILSCALE_AUTHKEY    tailnet key for automatic `tailscale up`
#   SKIP_LLAMA_CPP=1     do not build llama.cpp (VM / mock tests)

set -euo pipefail

# ---------------------------------------------------------------------------
# paths + globals
# ---------------------------------------------------------------------------
_LIB_SELF="${BASH_SOURCE[0]:-}"
if [ -n "$_LIB_SELF" ] && [ -f "$_LIB_SELF" ]; then
  _LIB_DIR="$(cd "$(dirname "$_LIB_SELF")" && pwd)"
else
  _LIB_DIR="$(pwd)"
fi
INSTALL_DIR="${INSTALL_DIR:-$(cd "$_LIB_DIR/.." && pwd)}"
INSTALL_LOG="${INSTALL_LOG:-$INSTALL_DIR/install.log}"
STATE_FILE="${STATE_FILE:-$INSTALL_DIR/.install-state}"
ENV_FILE="${ENV_FILE:-$INSTALL_DIR/dashboard/.env}"
ENV_EXAMPLE="${ENV_EXAMPLE:-$INSTALL_DIR/dashboard/.env.example}"
DRY_RUN="${DRY_RUN:-0}"
MOCK_GPU_TYPE="${MOCK_GPU_TYPE:-}"
GPU_OVERRIDE="${GPU_OVERRIDE:-}"
AMD_BACKEND="${AMD_BACKEND:-}"
SKIP_LLAMA_CPP="${SKIP_LLAMA_CPP:-0}"

TARGET_USER="${DASHBOARD_USER:-${SUDO_USER:-$(id -un)}}"
if [ "$TARGET_USER" = "root" ] && [ -n "${SUDO_USER:-}" ]; then
  TARGET_USER="$SUDO_USER"
fi
if id "$TARGET_USER" >/dev/null 2>&1; then
  TARGET_HOME="$(getent passwd "$TARGET_USER" | cut -d: -f6)"
  TARGET_GROUP="$(id -gn "$TARGET_USER")"
  TARGET_UID="$(id -u "$TARGET_USER")"
else
  TARGET_HOME="${HOME:-/root}"
  TARGET_GROUP="$(id -gn)"
  TARGET_UID="$(id -u)"
fi

PS4='+ '
# ---------------------------------------------------------------------------
# output
# ---------------------------------------------------------------------------
_c() { printf '\033[%sm' "$1"; }
log()  { printf '%s==>%s %s\n' "$(_c '1;36')" "$(_c 0)" "$*"; }
info() { printf '    %s\n' "$*"; }
ok()   { printf '%s  ok%s %s\n' "$(_c '1;32')" "$(_c 0)" "$*"; }
warn() { printf '%s warn%s %s\n' "$(_c '1;33')" "$(_c 0)" "$*" >&2; }
die()  { printf '%s fail%s %s\n' "$(_c '1;31')" "$(_c 0)" "$*" >&2; exit 1; }

section() {
  printf '\n%s\n' "------------------------------------------------------------------"
  log "$*"
}
is_dry() { [ "$DRY_RUN" = "1" ]; }
have() { command -v "$1" >/dev/null 2>&1; }

# run <cmd...>  — honours DRY_RUN
run() {
  if is_dry; then
    printf '    [dry-run]'; printf ' %q' "$@"; printf '\n'
    return 0
  fi
  printf '    +'; printf ' %q' "$@"; printf '\n'
  "$@"
}

# run_sh "<shell code>" — for short pipelines (dry-run aware)
run_sh() {
  if is_dry; then printf '    [dry-run] %s\n' "$*"; return 0; fi
  bash -euo pipefail -c "$*"
}

require_root() {
  if [ "$(id -u)" -eq 0 ]; then
    return 0
  fi
  if is_dry; then
    info "dry-run: root check skipped (no changes will be made)"
    return 0
  fi
  die "stage '$0' must run as root (use install.sh, or: sudo bash $0)"
}

# ---------------------------------------------------------------------------
# key=value state file shared between stages
# ---------------------------------------------------------------------------
state_set() {
  local key="$1" val="$2"
  if is_dry; then
    info "[dry-run] would record state: $key=$val"
    return 0
  fi
  if [ ! -f "$STATE_FILE" ]; then
    ( umask 077; : > "$STATE_FILE" )
  fi
  local tmp; tmp="$(mktemp)"
  awk -v k="$key" -v v="$val" '
    BEGIN { done = 0 }
    $0 ~ "^" k "=" { if (!done) { print k "=" v; done = 1 }; next }
    { print }
    END { if (!done) print k "=" v }
  ' "$STATE_FILE" > "$tmp"
  cat "$tmp" > "$STATE_FILE"
  rm -f "$tmp"
}

state_get() {
  local key="$1" default="${2:-}"
  if [ -f "$STATE_FILE" ]; then
    local val
    val="$(sed -n "s/^${key}=//p" "$STATE_FILE" | tail -1)"
    if [ -n "$val" ]; then printf '%s\n' "$val"; return 0; fi
  fi
  printf '%s\n' "$default"
}

# ---------------------------------------------------------------------------
# dashboard/.env helpers (0600, never committed)
# ---------------------------------------------------------------------------
env_get() {
  local key="$1" file="${2:-$ENV_FILE}"
  [ -f "$file" ] || return 1
  sed -n "s/^[[:space:]]*${key}=//p" "$file" | tail -1 \
    | sed -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'$//"
}

env_set() {
  local key="$1" val="$2" file="${3:-$ENV_FILE}"
  if is_dry; then
    printf '    [dry-run] set %s in %s\n' "$key" "$file"
    return 0
  fi
  mkdir -p "$(dirname "$file")"
  [ -f "$file" ] || : > "$file"
  chmod 600 "$file"
  local tmp; tmp="$(mktemp)"
  awk -v k="$key" -v v="$val" '
    BEGIN { done = 0 }
    $0 ~ "^[[:space:]]*" k "=" { if (!done) { print k "=" v; done = 1 }; next }
    { print }
    END { if (!done) print k "=" v }
  ' "$file" > "$tmp"
  cat "$tmp" > "$file"
  rm -f "$tmp"
}

# env_ensure <KEY> <random|value> [file] — only fills when empty
env_ensure() {
  local key="$1" how="$2" file="${3:-$ENV_FILE}" cur=""
  cur="$(env_get "$key" "$file" 2>/dev/null || true)"
  if [ -n "$cur" ]; then
    info "$key already set (${#cur} chars)"
    return 0
  fi
  local val="$how"
  [ "$how" = "random" ] && val="$(rand_hex 32)"
  env_set "$key" "$val" "$file"
  ok "$key generated"
}

# env_ensure_value <KEY> <value> [file] — only fills the key when it is empty/missing.
env_ensure_value() {
  local key="$1" val="$2" file="${3:-$ENV_FILE}" cur=""
  cur="$(env_get "$key" "$file" 2>/dev/null || true)"
  if [ -n "$cur" ]; then
    info "$key already set: $cur"
    return 0
  fi
  env_set "$key" "$val" "$file"
  ok "$key set to $val"
}

# expand_target_path <path> — expand a leading ~ to TARGET_HOME.
expand_target_path() {
  local p="$1"
  case "$p" in
    "~") printf '%s\n' "$TARGET_HOME" ;;
    "~/"*) printf '%s\n' "$TARGET_HOME/${p#\~/}" ;;
    *) printf '%s\n' "$p" ;;
  esac
}

# resolve_models_dir — explicit env > dashboard/.env > target default.
resolve_models_dir() {
  local val="${MODELS_DIR:-${MODELS_ROOT:-}}"
  if [ -z "$val" ]; then
    val="$(env_get MODELS_DIR "$ENV_FILE" 2>/dev/null || true)"
  fi
  if [ -z "$val" ]; then
    val="$(env_get MODELS_ROOT "$ENV_FILE" 2>/dev/null || true)"
  fi
  [ -n "$val" ] || val="$TARGET_HOME/.local/share/arch-local-ai/models"
  val="$(expand_target_path "$val")"
  printf '%s\n' "${val%/}"
}

# Backward-compatible name used by existing installer stages.
resolve_models_root() {
  resolve_models_dir
}

# resolve_dashboard_state — explicit env > dashboard/.env > dashboard/state.
resolve_dashboard_state() {
  local val="${DASHBOARD_STATE:-}"
  if [ -z "$val" ]; then
    val="$(env_get DASHBOARD_STATE "$ENV_FILE" 2>/dev/null || true)"
  fi
  [ -n "$val" ] || val="$INSTALL_DIR/dashboard/state"
  val="$(expand_target_path "$val")"
  printf '%s\n' "${val%/}"
}

# resolve_dashboard_log_dir — explicit env > dashboard/.env > dashboard/logs.
resolve_dashboard_log_dir() {
  local val="${DASHBOARD_LOG_DIR:-}"
  if [ -z "$val" ]; then
    val="$(env_get DASHBOARD_LOG_DIR "$ENV_FILE" 2>/dev/null || true)"
  fi
  [ -n "$val" ] || val="$INSTALL_DIR/dashboard/logs"
  val="$(expand_target_path "$val")"
  printf '%s\n' "${val%/}"
}

# ensure_target_dir <path> [mode] — create/chown a runtime directory to TARGET_USER.
ensure_target_dir() {
  local path="$1" mode="${2:-755}"
  [ -n "$path" ] || return 0
  if is_dry; then
    info "[dry-run] would create dir $path (mode $mode, owner $TARGET_USER:$TARGET_GROUP)"
    return 0
  fi
  install -d -o "$TARGET_USER" -g "$TARGET_GROUP" -m "$mode" "$path"
}

# i2c + udev access needed for OpenRGB on Intel/RGB hardware. Safe to call on
# any vendor (modules that do not exist just fail silently) and idempotent.
ensure_i2c_openrgb_ready() {
  local conf=/etc/modules-load.d/i2c.conf
  if is_dry; then
    info "[dry-run] would write $conf (i2c-dev, i2c-i801) and add $TARGET_USER to i2c group"
    return 0
  fi
  install -d -m 755 /etc/modules-load.d
  local tmp; tmp="$(mktemp)"
  [ -f "$conf" ] && cat "$conf" > "$tmp"
  local mod
  for mod in i2c-dev i2c-i801; do
    grep -Fqx -- "$mod" "$tmp" 2>/dev/null || printf '%s\n' "$mod" >> "$tmp"
  done
  install -m 0644 -o root -g root "$tmp" "$conf"
  rm -f "$tmp"
  modprobe i2c-dev 2>/dev/null || true
  modprobe i2c-i801 2>/dev/null || true
  if ! getent group i2c >/dev/null 2>&1; then
    groupadd --system i2c 2>/dev/null || true
  fi
  if getent group i2c >/dev/null 2>&1 && ! id -nG "$TARGET_USER" 2>/dev/null | grep -qw i2c; then
    usermod -aG i2c "$TARGET_USER"
    ok "added $TARGET_USER to i2c group (OpenRGB access)"
  fi
  if have udevadm; then
    udevadm control --reload-rules 2>/dev/null || true
    udevadm trigger --subsystem-match=i2c 2>/dev/null || true
  fi
  ok "i2c ready for OpenRGB: $conf"
}

rand_hex() { local n="${1:-32}"; openssl rand -hex "$n"; }

# ---------------------------------------------------------------------------
# GPU detection
# ---------------------------------------------------------------------------
gpu_lspci() { lspci 2>/dev/null | grep -iE 'vga|3d|display' || true; }

# Match AMD/ATI PCI descriptions without false positives from "Corporation".
gpu_text_is_amd() {
  printf '%s\n' "$1" | grep -qiE '\[amd/ati\]|advanced micro devices|radeon|(^|[^[:alpha:]])amd([^[:alpha:]]|$)|(^|[^[:alpha:]])ati([^[:alpha:]]|$)'
}

detect_gpu_vendor() {
  local forced="${GPU_OVERRIDE:-${MOCK_GPU_TYPE:-}}"
  if [ -n "$forced" ]; then
    printf '%s\n' "${forced^^}"
    return 0
  fi
  local line; line="$(gpu_lspci)"
  if printf '%s' "$line" | grep -qi 'nvidia'; then printf 'NVIDIA\n'
  elif gpu_text_is_amd "$line"; then printf 'AMD\n'
  else printf 'CPU\n'; fi
}

# ---------------------------------------------------------------------------
# package installers
# ---------------------------------------------------------------------------
pac_install() {
  local -a want=("$@") avail=()
  local p
  for p in "${want[@]}"; do
    if pacman -Si "$p" >/dev/null 2>&1; then
      avail+=("$p")
    elif pacman -Q "$p" >/dev/null 2>&1; then
      :
    else
      warn "package not in official repos, skipping: $p"
    fi
  done
  [ "${#avail[@]}" -gt 0 ] || return 0
  run pacman -S --needed --noconfirm "${avail[@]}"
}

# Required on minimal Arch before lspci detection or llama.cpp builds.
ensure_base_packages() {
  local -a pkgs=(base-devel cmake git pciutils python curl)
  if [ "${BASE_PACKAGES_READY:-0}" = "1" ]; then
    info "base packages already ensured"
    return 0
  fi
  if is_dry; then
    info "[dry-run] would run: sudo pacman -S --needed --noconfirm ${pkgs[*]}"
    return 0
  fi
  have pacman || die "pacman is required to install base packages"
  log "ensuring base packages: ${pkgs[*]}"
  run pacman -S --needed --noconfirm "${pkgs[@]}"
}

aur_helper() {
  if have yay; then printf 'yay\n'; return 0; fi
  if have paru; then printf 'paru\n'; return 0; fi
  return 1
}

ensure_aur_helper() {
  local helper
  if helper="$(aur_helper)"; then
    info "AUR helper: $helper"
    return 0
  fi
  log "Installing AUR helper (yay-bin)"
  if is_dry; then
    info "[dry-run] would build/install yay-bin"
    return 0
  fi
  pac_install base-devel git
  local tmp; tmp="$(mktemp -d /tmp/yay-bin.XXXXXX)"
  run git clone --depth=1 https://aur.archlinux.org/yay-bin.git "$tmp/yay-bin"
  chown -R "$TARGET_USER:$TARGET_GROUP" "$tmp"
  if ! runuser -u "$TARGET_USER" -- bash -lc "cd '$tmp/yay-bin' && makepkg -si --noconfirm"; then
    warn "yay-bin build failed — AUR packages will be skipped"
    rm -rf "$tmp"
    return 1
  fi
  rm -rf "$tmp"
  helper="$(aur_helper)" || return 1
  info "AUR helper: $helper"
}

aur_install() {
  local helper
  helper="$(aur_helper)" || { warn "no AUR helper, skipping: $*"; return 0; }
  run runuser -u "$TARGET_USER" -- "$helper" -S --needed --noconfirm "$@"
}

# ---------------------------------------------------------------------------
# small utilities
# ---------------------------------------------------------------------------
svc_exists() { systemctl list-unit-files "$1" >/dev/null 2>&1 && systemctl list-unit-files "$1" 2>/dev/null | grep -q '^'"$1"; }

enable_now() {
  local unit="$1"
  if svc_exists "$unit"; then
    run systemctl enable --now "$unit"
  else
    info "unit not present, skipping: $unit"
  fi
}

# Make TARGET_USER the Tailscale operator so the Dashboard can run
# tailscale up/down/logout without sudo. Idempotent: safe to run on every
# install/update, and retries briefly while tailscaled finishes starting.
ensure_tailscale_operator() {
  if is_dry; then
    info "[dry-run] would run: sudo tailscale set --operator=$TARGET_USER"
    return 0
  fi
  if ! have tailscale; then
    warn "tailscale binary missing — cannot set operator for $TARGET_USER"
    return 1
  fi
  local ts_ok=0 ts_try
  for ts_try in 1 2 3 4 5 6 7 8; do
    if [ "$(id -u)" -eq 0 ]; then
      if tailscale set --operator="$TARGET_USER" >/dev/null 2>&1; then
        ts_ok=1
        break
      fi
    elif have sudo; then
      if sudo -n tailscale set --operator="$TARGET_USER" >/dev/null 2>&1; then
        ts_ok=1
        break
      fi
    fi
    sleep 1
  done
  if [ "$ts_ok" = "1" ]; then
    ok "tailscale operator: $TARGET_USER (Dashboard can sign in without sudo)"
    return 0
  fi
  warn "could not set tailscale operator — run: sudo tailscale set --operator=$TARGET_USER"
  return 1
}

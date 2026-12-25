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
PACMAN_DB_LOCK="${PACMAN_DB_LOCK:-/var/lib/pacman/db.lck}"
DKMS_SRC_DIR="${DKMS_SRC_DIR:-/usr/src}"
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
# package-manager / kernel / DKMS safety guards
# ---------------------------------------------------------------------------
pacman_is_locked() { [ -e "${PACMAN_DB_LOCK:-/var/lib/pacman/db.lck}" ]; }

# check_pacman_unlocked — warn clearly and return 1 when db.lck exists.
check_pacman_unlocked() {
  local lock="${PACMAN_DB_LOCK:-/var/lib/pacman/db.lck}"
  if [ -e "$lock" ]; then
    warn "พบไฟล์ lock ของ pacman ค้างอยู่: $lock"
    warn "อาจมี pacman/yay/paru กำลังอัปเดตหรือถูกตัดกลางคัน — ห้ามเริ่มอัปเดตซ้อน"
    warn "ห้ามลบ lock ถ้ายังมี pacman ทำงาน; ตรวจสอบก่อน: pgrep -a pacman || true; pgrep -a yay || true; pgrep -a paru || true"
    warn "ถ้าแน่ใจว่าไม่มี pacman ทำงานแล้ว: sudo rm -f $lock แล้วรันใหม่"
    return 1
  fi
  return 0
}

require_pacman_unlocked() {
  if check_pacman_unlocked; then return 0; fi
  if is_dry; then
    info "[dry-run] would stop here until the pacman lock is cleared"
    return 0
  fi
  if [ "${ALLOW_PACMAN_LOCK:-0}" = "1" ]; then
    warn "ALLOW_PACMAN_LOCK=1 — ดำเนินการต่อแม้มี pacman lock (ไม่แนะนำ)"
    return 0
  fi
  die "ยกเลิกก่อนเริ่ม: พบ $PACMAN_DB_LOCK — ตรวจสอบ/แก้ pacman lock ก่อนแล้วรันใหม่"
}

# Detect the Dashboard Web Terminal (PTY spawned by dashboard/server.py).
# Sudo strips custom env vars, so also walk the /proc ancestor chain.
dashboard_web_terminal_active() {
  if [ "${ARCH_AI_WEB_TERMINAL:-0}" = "1" ]; then return 0; fi
  local pid="${PPID:-0}" cmd ppid depth=0 seen_dashboard=0 seen_login_shell=0
  while [ "${pid:-0}" -gt 1 ] && [ "$depth" -lt 40 ]; do
    cmd="$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null || true)"
    case "$cmd" in
      *dashboard/server.py*|*arch-ai-dashboard*) seen_dashboard=1 ;;
    esac
    case "$cmd" in
      *"--login -i"*|*"-i --login"*|*"bash --login"*) seen_login_shell=1 ;;
    esac
    ppid="$(awk '/^PPid:/{print $2}' "/proc/$pid/status" 2>/dev/null || true)"
    [ -n "$ppid" ] || break
    pid="$ppid"
    depth=$((depth + 1))
  done
  [ "$seen_dashboard" = "1" ] && [ "$seen_login_shell" = "1" ]
}

web_terminal_safety_note() {
  local dir="${INSTALL_DIR:-$PWD}"
  warn "ตรวจพบการรันผ่าน Dashboard Web Terminal — การ restart arch-ai-dashboard.service อาจตัด terminal/สคริปต์กลางคัน"
  warn "แนะนำรันใน tmux: tmux new -s arch-ai-update \"cd $dir && ./install.sh\""
  warn "หรือ systemd-run: systemd-run --user --collect --pty --wait --unit=arch-ai-update bash -c 'cd $dir && ./install.sh'"
  info "จะเลื่อนการ restart arch-ai-dashboard.service ไปเป็นขั้นตอนสุดท้ายหลังงานอื่นทั้งหมดจบ"
}

pacman_pkg_version() {
  local pkg="$1"
  pacman -Q "$pkg" 2>/dev/null | awk 'NR==1 {print $2}'
}

# kernel_header_status <kernel-pkg> <headers-pkg>
# stdout: ok <ver> | mismatch <kernel_ver> <headers_ver> |
#         missing_headers <kernel_ver> | missing_kernel
# rc: 0 aligned, 1 headers missing, 2 version mismatch, 3 kernel missing.
kernel_header_status() {
  local kpkg="$1" hpkg="$2" kver hver
  kver="$(pacman_pkg_version "$kpkg")"
  hver="$(pacman_pkg_version "$hpkg")"
  if [ -z "$kver" ]; then
    printf 'missing_kernel\n'
    return 3
  fi
  if [ -z "$hver" ]; then
    printf 'missing_headers %s\n' "$kver"
    return 1
  fi
  if [ "$kver" != "$hver" ]; then
    printf 'mismatch %s %s\n' "$kver" "$hver"
    return 2
  fi
  printf 'ok %s\n' "$kver"
  return 0
}

dkms_nvidia_lines() {
  dkms status 2>/dev/null | grep -E '^nvidia([^/]*)?/' || true
}

# dkms_status_installed_for <kernel-version> [dkms-status-text]
dkms_status_installed_for() {
  local kver="$1"
  local status_text
  if [ "$#" -ge 2 ]; then
    status_text="$2"
  else
    status_text="$(dkms status 2>/dev/null || true)"
  fi
  [ -n "$kver" ] || return 1
  printf '%s\n' "$status_text" \
    | grep -E '^nvidia([^/]*)?/' \
    | grep -F ", $kver," \
    | grep -q 'installed'
}

# mkinitcpio -P can exit 0 while still warning that the nvidia module is
# missing; treat that warning as a hard failure.
mkinitcpio_log_has_missing_nvidia() {
  local log_file="$1"
  [ -f "$log_file" ] || return 1
  grep -Eq "ERROR: module not found:.*nvidia" "$log_file"
}

# Read module/version from /usr/src/nvidia*/dkms.conf (for `dkms add`).
dkms_nvidia_source_pair() {
  local src_root="${DKMS_SRC_DIR:-/usr/src}" conf mod ver
  for conf in "$src_root"/nvidia*/dkms.conf; do
    [ -f "$conf" ] || continue
    mod="$(sed -n 's/^[[:space:]]*PACKAGE_NAME=//p' "$conf" | head -1 | sed -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'$//" | tr -d '[:space:]')"
    ver="$(sed -n 's/^[[:space:]]*PACKAGE_VERSION=//p' "$conf" | head -1 | sed -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'$//" | tr -d '[:space:]')"
    if [ -n "$mod" ] && [ -n "$ver" ]; then
      printf '%s/%s\n' "$mod" "$ver"
      return 0
    fi
  done
  return 1
}

# ---------------------------------------------------------------------------
# DKMS validation — nvidia-open-dkms / nvidia-dkms must be `installed` for
# every installed kernel before mkinitcpio -P. Fresh installs can be left at
# `added`, which boots without the NVIDIA module (GPU: n/a).
# ---------------------------------------------------------------------------
installed_kernel_versions() {
  local modules_dir="${KERNEL_MODULES_DIR:-/usr/lib/modules}" kdir
  if [ -d "$modules_dir" ]; then
    for kdir in "$modules_dir"/*; do
      if [ -d "$kdir" ]; then basename "$kdir"; fi
    done
  fi
  # Always include the running kernel (may be a custom kernel).
  uname -r
}

# ensure_nvidia_dkms_built <pkg> <kernel-version...>
# Strict: returns non-zero (with clear Thai instructions + DO NOT REBOOT) if
# dkms status stays empty or does not report `installed` for the latest kernel.
# In dry-run it shows the plan and returns 0 without changing anything.
ensure_nvidia_dkms_built() {
  local pkg="$1"; shift
  local -a kernels=("$@")
  [ "${#kernels[@]}" -gt 0 ] || kernels=("$(uname -r)")
  local latest status pair kver
  latest="$(printf '%s\n' "${kernels[@]}" | sort -V | tail -1)"
  status="$(dkms status 2>/dev/null || true)"
  pair="$(printf '%s\n' "$status" | sed -n 's#^\(nvidia[^/]*/[^,]*\),.*#\1#p' | head -1)"
  if [ -z "$status" ]; then
    warn "dkms status ว่าง — ยังไม่มี DKMS module ใดถูก build/install"
  elif [ -z "$pair" ]; then
    warn "ไม่พบ NVIDIA module ใน dkms status (พบ: $(printf '%s' "$status" | tr '\n' ';'))"
  fi

  local -a missing_k=()
  for kver in "${kernels[@]}"; do
    if dkms_status_installed_for "$kver" "$status"; then
      info "dkms: ${pair:-nvidia} installed for $kver"
    else
      missing_k+=("$kver")
    fi
  done
  if [ "${#missing_k[@]}" -eq 0 ]; then
    if ! dkms_status_installed_for "$latest" "$status"; then
      warn "dkms status ไม่แสดง installed สำหรับ kernel ล่าสุด ($latest)"
      warn "ห้ามรีบูต (DO NOT REBOOT) จนกว่า dkms status และ mkinitcpio -P จะผ่านสะอาด"
      return 1
    fi
    info "dkms: ${pair:-nvidia} installed for latest kernel $latest"
    return 0
  fi

  if is_dry; then
    warn "dkms ยังไม่ installed สำหรับ kernel: ${missing_k[*]} (latest: $latest)"
    if [ -z "$pair" ]; then
      info "[dry-run] would run: dkms add (from ${DKMS_SRC_DIR:-/usr/src}/nvidia*/dkms.conf)"
    fi
    for kver in "${missing_k[@]}"; do
      info "[dry-run] would run: dkms autoinstall -k $kver (and dkms install <module/version> -k $kver if available)"
    done
    info "[dry-run] would verify dkms status shows installed for latest kernel $latest"
    return 0
  fi

  if ! have dkms; then
    warn "dkms not found — cannot build $pkg"
    warn "วิธีแก้: sudo pacman -Syu --needed dkms ${KERNEL_PKGS[*]:-linux} ${HEADERS_PKGS[*]:-linux-headers} $pkg"
    warn "          sudo dkms autoinstall -k $latest && sudo mkinitcpio -P"
    warn "ห้ามรีบูต (DO NOT REBOOT) จนกว่า dkms status และ mkinitcpio -P จะผ่านสะอาด"
    return 1
  fi

  if [ -z "$pair" ]; then
    pair="$(dkms_nvidia_source_pair || true)"
    if [ -n "$pair" ]; then
      local mod="${pair%%/*}" ver="${pair#*/}"
      log "dkms add: $pair"
      run dkms add -m "$mod" -v "$ver" || run dkms add "$mod/$ver" || true
    fi
  fi
  for kver in "${missing_k[@]}"; do
    log "building $pkg for kernel $kver"
    if [ -n "$pair" ]; then
      run dkms install "$pair" -k "$kver" || true
    fi
    run dkms autoinstall -k "$kver" || true
  done
  status="$(dkms status 2>/dev/null || true)"
  local -a still=()
  for kver in "${kernels[@]}"; do
    if dkms_status_installed_for "$kver" "$status"; then
      ok "dkms: ${pair:-nvidia} installed for $kver"
    else
      still+=("$kver")
    fi
  done
  if [ "${#still[@]}" -gt 0 ] || ! dkms_status_installed_for "$latest" "$status"; then
    warn "DKMS ยังไม่พร้อมสำหรับ kernel: ${still[*]:-${kernels[*]}} (latest: $latest)"
    warn "dkms status ปัจจุบัน: $(printf '%s' "${status:-<empty>}" | tr '\n' ';')"
    warn "วิธีแก้: sudo pacman -Syu --needed dkms ${KERNEL_PKGS[*]:-linux} ${HEADERS_PKGS[*]:-linux-headers} $pkg"
    warn "          sudo dkms add -m <module> -v <version>   # ตรวจ /usr/src/*/dkms.conf"
    warn "          sudo dkms autoinstall -k $latest"
    warn "          sudo mkinitcpio -P"
    warn "ห้ามรีบูต (DO NOT REBOOT) จนกว่า 'dkms status' จะแสดง installed สำหรับ $latest และ 'sudo mkinitcpio -P' ผ่านสะอาด"
    return 1
  fi
  info "dkms: ${pair:-nvidia} installed for latest kernel $latest"
  return 0
}

# Schedule arch-ai-dashboard.service restart detached from the caller's
# cgroup so a Web Terminal/install.sh process is not killed mid-final-step.
schedule_dashboard_service_restart() {
  local svc="${DASHBOARD_SERVICE_NAME:-arch-ai-dashboard.service}"
  local user="${TARGET_USER:-$(id -un)}" home="${TARGET_HOME:-$HOME}"
  local uid="${TARGET_UID:-$(id -u)}"
  local -a run_env=(env "HOME=$home" "XDG_RUNTIME_DIR=/run/user/$uid" "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$uid/bus")
  if is_dry; then
    info "[dry-run] would schedule detached restart of $svc as $user (systemd-run --user --on-active=1, fallback systemctl --user --no-block restart)"
    return 0
  fi
  if [ "$(id -u)" -eq 0 ] && [ "$user" != "root" ]; then
    if have systemd-run; then
      if runuser -u "$user" -- "${run_env[@]}" systemd-run --user --collect --quiet \
          --unit="arch-ai-dashboard-restart-$(date +%s)" --on-active=1 \
          /usr/bin/systemctl --user --no-block restart "$svc"; then
        return 0
      fi
    fi
    runuser -u "$user" -- "${run_env[@]}" systemctl --user --no-block restart "$svc"
  else
    if [ "$(id -u)" -ne 0 ] && have systemd-run; then
      if systemd-run --user --collect --quiet \
          --unit="arch-ai-dashboard-restart-$(date +%s)" --on-active=1 \
          /usr/bin/systemctl --user --no-block restart "$svc"; then
        return 0
      fi
    fi
    systemctl --user --no-block restart "$svc"
  fi
}

# ---------------------------------------------------------------------------
# package installers
# ---------------------------------------------------------------------------
pac_install() {
  require_pacman_unlocked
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
  # -Syu (never -Sy): refresh sync DB and upgrade in one transaction so a
  # newer package database can never perform a partial upgrade.
  run pacman -Syu --needed --noconfirm "${avail[@]}"
}

# Required on minimal Arch before lspci detection or llama.cpp builds.
ensure_base_packages() {
  local -a pkgs=(base-devel cmake git pciutils python curl)
  if [ "${BASE_PACKAGES_READY:-0}" = "1" ]; then
    info "base packages already ensured"
    return 0
  fi
  if is_dry; then
    info "[dry-run] would run: sudo pacman -Syu --needed --noconfirm ${pkgs[*]}"
    return 0
  fi
  require_pacman_unlocked
  have pacman || die "pacman is required to install base packages"
  log "ensuring base packages: ${pkgs[*]}"
  run pacman -Syu --needed --noconfirm "${pkgs[@]}"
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

# Arch's cloudflared package ships no systemd unit, so the Dashboard/installer
# creates this one when missing. It runs a token tunnel from TOKEN_FILE so the
# token can be updated from the web UI without editing the unit.
cloudflared_ensure_unit() {
  local bin="${1:-}" token_file="${2:-/etc/cloudflared/token}"
  local unit="${CLOUDFLARE_UNIT_FILE:-/etc/systemd/system/cloudflared.service}"
  if [ -z "$bin" ] || [ ! -x "$bin" ]; then
    warn "cloudflared binary not found — cannot create systemd unit"
    return 1
  fi
  if [ ! -e "$unit" ]; then
    if is_dry; then
      info "[dry-run] would write $unit (ExecStart=$bin --no-autoupdate tunnel run --token-file $token_file)"
      return 0
    fi
    cat > "$unit" <<EOF
[Unit]
Description=Cloudflare Tunnel (cloudflared)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStart=$bin --no-autoupdate tunnel run --token-file $token_file
Restart=always
RestartSec=5
TimeoutStopSec=15
LimitNOFILE=65536

[Install]
WantedBy=multi-user.target
EOF
    chmod 644 "$unit"
    ok "created systemd unit: $unit"
  fi
  if is_dry; then
    info "[dry-run] would systemctl daemon-reload"
    return 0
  fi
  systemctl daemon-reload >/dev/null 2>&1 || true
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

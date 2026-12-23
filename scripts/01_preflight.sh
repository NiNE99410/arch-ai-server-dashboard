#!/usr/bin/env bash
# Stage 01 — system audit / preflight.
#
# Installs the required base packages if still missing (needed for lspci and
# later llama.cpp builds), detects hardware + OS state, and records the result in
#   $INSTALL_DIR/.install-state  (GPU_VENDOR, AMD_BACKEND, ...)
# so later stages do not have to guess.
set -euo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"
require_root

section "01 · preflight audit"
info "install dir : $INSTALL_DIR"
info "target user : $TARGET_USER ($TARGET_HOME)"
info "dry-run     : $DRY_RUN"
info "mock gpu    : ${MOCK_GPU_TYPE:-<autodetect>}"
info "gpu override: ${GPU_OVERRIDE:-<auto>}"

# --- OS -------------------------------------------------------------------
if [ -f /etc/arch-release ]; then
  ok "Arch Linux detected ($(cat /etc/arch-release 2>/dev/null || echo arch))"
else
  warn "this is not Arch Linux — pacman stages will fail"
fi
info "kernel      : $(uname -r)"
info "machine     : $(uname -m)"
command -v pacman >/dev/null 2>&1 || die "pacman not found"

# --- base packages --------------------------------------------------------
section "base packages"
ensure_base_packages

# --- boot / bootloader ----------------------------------------------------
section "boot configuration"
DETECTED_TARGET="$(systemctl get-default 2>/dev/null || echo unknown)"
info "default target : $DETECTED_TARGET"
info "cmdline        : $(cat /proc/cmdline)"
if [ -d /boot/loader/entries ] || [ -d /efi/loader/entries ] || [ -d /boot/efi/loader/entries ]; then
  BOOTLOADER="systemd-boot"
elif command -v grub-mkconfig >/dev/null 2>&1 || [ -f /boot/grub/grub.cfg ]; then
  BOOTLOADER="grub"
elif [ -f /etc/default/limine ] || command -v limine-update >/dev/null 2>&1; then
  BOOTLOADER="limine"
else
  BOOTLOADER="unknown"
fi
info "bootloader     : $BOOTLOADER"
case "$BOOTLOADER" in
  systemd-boot)
    for d in /boot/loader/entries /efi/loader/entries /boot/efi/loader/entries; do
      for f in "$d"/*.conf; do
        [ -e "$f" ] || continue
        info "  $(basename "$f"): $(sed -n 's/^options //p' "$f" | head -1)"
      done
    done ;;
  grub)
    info "  /etc/default/grub: $(grep -E '^GRUB_CMDLINE_LINUX' /etc/default/grub 2>/dev/null | head -2 | tr '\n' ' ')" ;;
esac
state_set BOOTLOADER "$BOOTLOADER"
state_set PREVIOUS_TARGET "$DETECTED_TARGET"

# --- CPU / RAM / disk -----------------------------------------------------
section "hardware"
CPU_MODEL="$(awk -F': ' '/model name/{print $2; exit}' /proc/cpuinfo 2>/dev/null || echo unknown)"
info "cpu     : $CPU_MODEL"
info "cores   : $(nproc)"
info "ram     : $(awk '/MemTotal/{printf "%.1f GiB\n", $2/1048576}' /proc/meminfo)"
info "swap    : $(awk '/SwapTotal/{printf "%.1f GiB\n", $2/1048576}' /proc/meminfo)"
info "root fs : $(df -h / | awk 'NR==2{print $4" free of "$2}')"
MODELS_PATH="$(resolve_models_dir)"
if [ -d "$MODELS_PATH" ]; then
  info "models  : $MODELS_PATH ($(du -sh "$MODELS_PATH" 2>/dev/null | cut -f1))"
else
  warn "models dir missing (created later): $MODELS_PATH"
fi

# --- GPU ------------------------------------------------------------------
section "gpu detection"
DETECTED_GPU="${MOCK_GPU_TYPE:-$(gpu_lspci)}"
[ -n "$DETECTED_GPU" ] || DETECTED_GPU="none (headless / VM)"
printf '%s\n' "$DETECTED_GPU" | while IFS= read -r _gpu_line; do
  [ -n "$_gpu_line" ] && info "pci     : $_gpu_line"
done
GPU_VENDOR="$(detect_gpu_vendor)"
AMD_BACKEND="${AMD_BACKEND:-vulkan}"
state_set GPU_VENDOR "$GPU_VENDOR"
state_set DETECTED_GPU "$DETECTED_GPU"
state_set AMD_BACKEND "$AMD_BACKEND"
ok "gpu vendor: $GPU_VENDOR"
if [ "$GPU_VENDOR" = "AMD" ]; then
  info "amd backend: $AMD_BACKEND"
fi
if [ -n "$GPU_OVERRIDE" ]; then
  info "gpu selected: $GPU_OVERRIDE (forced/confirmed)"
fi
if [ -n "$MOCK_GPU_TYPE" ]; then
  warn "MOCK GPU MODE — nvidia-smi will be faked, drivers are NOT installed"
fi

if [ "$GPU_VENDOR" = "NVIDIA" ] && [ -z "$MOCK_GPU_TYPE" ]; then
  if command -v nvidia-smi >/dev/null 2>&1; then
    nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader 2>/dev/null | while IFS= read -r l; do info "nvidia  : $l"; done || true
  else
    warn "NVIDIA GPU present but nvidia-smi missing — stage 02 installs the driver"
  fi
  MODPROBE_STATE="$(lsmod 2>/dev/null | awk '$1=="nvidia"{print "loaded"}' | head -1)"
  info "nvidia module: ${MODPROBE_STATE:-not loaded}"
fi

# --- AI runtimes present today -------------------------------------------
section "ai runtimes / services (current state)"
for bin in llama-swap llama-server docker tailscale sshd qrencode openssl python3 node npm jq git curl; do
  if have "$bin"; then info "bin $bin: $(command -v "$bin")"; else info "bin $bin: MISSING"; fi
done
for unit in llama-swap.service sshd.service tailscaled.service docker.service; do
  printf '    unit %-28s enabled=%-9s active=%s\n' "$unit" \
    "$(systemctl is-enabled "$unit" 2>/dev/null || echo -)" \
    "$(systemctl is-active "$unit" 2>/dev/null || echo -)"
done
for unit in arch-ai-dashboard.service comfyui.service; do
  printf '    user %-28s enabled=%-9s active=%s\n' "$unit" \
    "$(runuser -u "$TARGET_USER" -- systemctl --user is-enabled "$unit" 2>/dev/null || echo -)" \
    "$(runuser -u "$TARGET_USER" -- systemctl --user is-active "$unit" 2>/dev/null || echo -)" || true
done

# --- repo payload ---------------------------------------------------------
section "installer payload"
missing=0
for f in dashboard/server.py dashboard/.env.example scripts/05_dashboard_setup.sh; do
  if [ -e "$INSTALL_DIR/$f" ]; then info "present: $f"; else warn "missing: $f"; missing=1; fi
done
[ "$missing" -eq 0 ] || warn "repo checkout looks incomplete — re-clone before installing"

# --- network --------------------------------------------------------------
section "network"
if curl -fsS -m 8 -o /dev/null https://archlinux.org/ 2>/dev/null; then ok "archlinux.org reachable"; else warn "cannot reach archlinux.org"; fi
if curl -fsS -m 8 -o /dev/null https://github.com/ 2>/dev/null; then ok "github.com reachable"; else warn "cannot reach github.com (llama.cpp / llama-swap download may fail)"; fi
info "hostname: $(uname -n)"

# --- ports ----------------------------------------------------------------
section "ports in use"
ss -lntp 2>/dev/null | awk 'NR==1 || /:(22|1234|3000|3001|8188|11434) /' || true

section "preflight summary"
cat <<EOF
    gpu vendor       : $GPU_VENDOR
    amd backend      : $AMD_BACKEND
    bootloader       : $BOOTLOADER
    default target   : $DETECTED_TARGET
    install dir      : $INSTALL_DIR
    dashboard user   : $TARGET_USER
    state file       : $STATE_FILE
EOF
ok "preflight complete"

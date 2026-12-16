#!/usr/bin/env bash
# Stage 02 — system dependencies: base tools, GPU drivers, docker, AUR helper.
# Idempotent: pacman --needed skips what is already installed.
set -euo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"
require_root

GPU_VENDOR="$(state_get GPU_VENDOR "$(detect_gpu_vendor)")"
section "02 · system dependencies (gpu=$GPU_VENDOR)"

# --- keyring + base -------------------------------------------------------
log "base packages"
run pacman -Sy --needed --noconfirm archlinux-keyring
pac_install \
  base-devel git curl wget jq openssl rsync unzip zip p7zip \
  python python-pip nodejs npm \
  qrencode lsof htop btop lm_sensors cpupower pciutils \
  iproute2 iputils bind

# --- AUR helper -----------------------------------------------------------
ensure_aur_helper || warn "continuing without AUR helper"

# --- GPU drivers ----------------------------------------------------------
section "gpu drivers"
KERNEL="$(uname -r)"
case "$KERNEL" in
  *lts*)   HEADERS="linux-lts-headers" ;;
  *zen*)   HEADERS="linux-zen-headers" ;;
  *hardened*) HEADERS="linux-hardened-headers" ;;
  *)       HEADERS="linux-headers" ;;
esac

if [ -n "$MOCK_GPU_TYPE" ]; then
  warn "mock GPU mode: skipping real driver installation (drivers are faked)"
elif [ "$GPU_VENDOR" = "NVIDIA" ]; then
  log "NVIDIA driver + CUDA (kernel headers: $HEADERS)"
  pac_install dkms "$HEADERS" nvidia-dkms nvidia-utils nvidia-settings cuda
  if is_dry; then
    info "[dry-run] would modprobe nvidia modules"
  else
    printf 'nvidia\nnvidia_modeset\nnvidia_uvm\nnvidia_drm\n' > /etc/modules-load.d/nvidia.conf
    modprobe nvidia 2>/dev/null || warn "modprobe nvidia failed (reboot required after install)"
    modprobe nvidia_uvm 2>/dev/null || true
    modprobe nvidia_modeset 2>/dev/null || true
    if command -v nvidia-smi >/dev/null 2>&1; then
      nvidia-smi --query-gpu=name,driver_version --format=csv,noheader || warn "nvidia-smi not responding yet (reboot may be needed)"
    fi
  fi
  # Container GPU passthrough (needed by dockerised backends).
  if aur_install nvidia-container-toolkit; then
    if is_dry; then
      info "[dry-run] would run: nvidia-ctk runtime configure --runtime=docker"
    elif have nvidia-ctk; then
      run nvidia-ctk runtime configure --runtime=docker
    else
      warn "nvidia-ctk not available — GPU containers will not see the card"
    fi
  fi
elif [ "$GPU_VENDOR" = "AMD" ]; then
  log "AMD/ROCm userspace"
  pac_install mesa vulkan-radeon libva-mesa-driver libva-utils
  aur_install rocm-hip-sdk || warn "rocm-hip-sdk unavailable — llama.cpp HIP build may be skipped"
elif [ "$GPU_VENDOR" = "INTEL" ]; then
  log "Intel graphics userspace"
  pac_install mesa vulkan-intel intel-media-driver
else
  warn "no supported GPU detected — CPU-only stack"
fi

# --- docker ---------------------------------------------------------------
section "docker"
pac_install docker docker-compose
run systemctl enable --now docker.socket
if id -nG "$TARGET_USER" 2>/dev/null | grep -qw docker; then
  info "$TARGET_USER already in docker group"
else
  run usermod -aG docker "$TARGET_USER"
  warn "docker group added — the user must re-login for it to take effect"
fi

# --- dashboard runtime ----------------------------------------------------
section "dashboard runtime"
pac_install openssh tailscale
ok "stage 02 complete (reboot recommended if the NVIDIA driver was just installed)"

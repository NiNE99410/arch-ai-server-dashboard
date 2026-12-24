#!/usr/bin/env bash
# Stage 02 — system dependencies: base tools, GPU drivers, docker, AUR helper.
# Idempotent: pacman --needed skips what is already installed.
set -euo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"
require_root
require_pacman_unlocked

# Ensure lspci/compiler basics even when this stage is run standalone.
ensure_base_packages
GPU_VENDOR="$(state_get GPU_VENDOR "$(detect_gpu_vendor)")"
AMD_BACKEND="$(state_get AMD_BACKEND "${AMD_BACKEND:-vulkan}")"
GPU_SECTION="gpu=$GPU_VENDOR"
if [ "$GPU_VENDOR" = "AMD" ]; then
  GPU_SECTION="$GPU_SECTION, amd=$AMD_BACKEND"
fi
section "02 · system dependencies ($GPU_SECTION)"

# --- keyring + base -------------------------------------------------------
log "base packages"
# Never `pacman -Sy`: refresh sync DB + upgrade in one transaction so the
# package DB can never become newer than the installed kernel/headers.
run pacman -Syu --needed --noconfirm archlinux-keyring
pac_install \
  base-devel cmake ninja git curl wget jq openssl rsync unzip zip p7zip pkgconf \
  python python-pip nodejs npm \
  qrencode lsof htop btop lm_sensors cpupower pciutils \
  iproute2 iputils bind

# --- AUR helper -----------------------------------------------------------
ensure_aur_helper || warn "continuing without AUR helper"

# --- GPU drivers ----------------------------------------------------------
section "gpu drivers"
KERNEL="$(uname -r)"
# Kernel + matching headers must be upgraded together with nvidia-open-dkms.
# Prefer every installed Arch kernel flavor; fall back to the running kernel's
# flavor when pacman does not own it (custom/VM kernel).
KERNEL_PKGS=()
HEADERS_PKGS=()
for _kernel_pkg in linux linux-lts linux-zen linux-hardened; do
  if pacman -Q "$_kernel_pkg" >/dev/null 2>&1; then
    KERNEL_PKGS+=("$_kernel_pkg")
    HEADERS_PKGS+=("${_kernel_pkg}-headers")
  fi
done
if [ "${#KERNEL_PKGS[@]}" -eq 0 ]; then
  case "$KERNEL" in
    *lts*)      _kernel_pkg=linux-lts ;;
    *zen*)      _kernel_pkg=linux-zen ;;
    *hardened*) _kernel_pkg=linux-hardened ;;
    *)          _kernel_pkg=linux ;;
  esac
  KERNEL_PKGS=("$_kernel_pkg")
  HEADERS_PKGS=("${_kernel_pkg}-headers")
fi
unset _kernel_pkg
HEADERS="${HEADERS_PKGS[*]}"
for _i in "${!KERNEL_PKGS[@]}"; do
  _kp="${KERNEL_PKGS[$_i]}"
  _hp="${HEADERS_PKGS[$_i]}"
  _st="$(kernel_header_status "$_kp" "$_hp")" && _rc=0 || _rc=$?
  case "$_rc" in
    0) info "kernel/headers aligned: $_kp + $_hp (${_st})" ;;
    1) warn "kernel headers missing ($_st) — will install $_kp + $_hp together with the NVIDIA driver" ;;
    2) warn "kernel/headers version mismatch ($_st) — will upgrade $_kp + $_hp + NVIDIA driver in one transaction" ;;
    *) warn "kernel package not owned by pacman ($_st) — will install $_kp + $_hp together with the NVIDIA driver" ;;
  esac
done
unset _i _kp _hp _st _rc

NVIDIA_CONFIG_CHANGED=0
NVIDIA_REBOOT_NEEDED=0
NVIDIA_MKINITCPIO_FAILED=0
NVIDIA_BOOTLOADER_FOUND=0

backup_file_once() {
  local path="$1" backup="${1}.bak.local-ai"
  if [ -f "$path" ] && [ ! -e "$backup" ]; then
    cp -a "$path" "$backup" || warn "could not back up $path"
    info "backup: $backup"
  fi
}

apply_file_if_changed() {
  local tmp="$1" dest="$2" mode="$3" label="$4"
  if [ -f "$dest" ] && cmp -s "$tmp" "$dest"; then
    rm -f "$tmp"
    info "$label: already up to date"
    return 0
  fi
  if is_dry; then
    info "[dry-run] would update $label: $dest"
    rm -f "$tmp"
    NVIDIA_CONFIG_CHANGED=1
    return 0
  fi
  backup_file_once "$dest"
  local stage="${dest}.tmp.$$"
  if install -D -m "$mode" -o root -g root "$tmp" "$stage" && mv -f "$stage" "$dest"; then
    rm -f "$tmp" "$stage"
    NVIDIA_CONFIG_CHANGED=1
    ok "$label updated: $dest"
    return 0
  fi
  rm -f "$tmp" "$stage"
  warn "could not update $label: $dest"
  return 1
}

ensure_nouveau_blacklist() {
  local dest=/etc/modprobe.d/blacklist-nouveau.conf
  local tmp; tmp="$(mktemp)"
  [ -f "$dest" ] && cat "$dest" > "$tmp"
  if [ -s "$tmp" ] && [ -n "$(tail -c 1 "$tmp")" ]; then
    printf '\n' >> "$tmp"
  fi
  local line
  for line in "blacklist nouveau" "options nouveau modeset=0"; do
    grep -Fqx -- "$line" "$tmp" 2>/dev/null || printf '%s\n' "$line" >> "$tmp"
  done
  apply_file_if_changed "$tmp" "$dest" 0644 "nouveau blacklist"
}

ensure_nvidia_modprobe() {
  local dest=/etc/modprobe.d/nvidia.conf
  local tmp; tmp="$(mktemp)"
  [ -f "$dest" ] && cat "$dest" > "$tmp"
  local new; new="$(mktemp)"
  awk '
    BEGIN { found = 0 }
    /^[[:space:]]*options[[:space:]]+nvidia[-_]drm([[:space:]]|$)/ && !found {
      found = 1
      if ($0 ~ /(^|[[:space:]])modeset=0([[:space:]]|$)/) {
        sub(/modeset=0/, "modeset=1")
      } else if ($0 !~ /(^|[[:space:]])modeset=1([[:space:]]|$)/) {
        $0 = $0 " modeset=1"
      }
    }
    { print }
    END { if (!found) print "options nvidia_drm modeset=1" }
  ' "$tmp" > "$new"
  rm -f "$tmp"
  apply_file_if_changed "$new" "$dest" 0644 "NVIDIA DRM modeset"
}

ensure_mkinitcpio_modules() {
  local conf=/etc/mkinitcpio.conf
  if [ ! -f "$conf" ]; then
    warn "mkinitcpio.conf not found — cannot add NVIDIA early KMS modules"
    return 1
  fi
  local tmp; tmp="$(mktemp)"
  awk '
    BEGIN {
      done = 0; printed = 0
      nmods = split("nvidia nvidia_modeset nvidia_uvm nvidia_drm", order, " ")
    }
    /^[[:space:]]*MODULES=\(/ && !done {
      done = 1
      line = $0
      prefix = line; sub(/\(.*/, "", prefix)
      rest = line; sub(/^[^\(]*\(/, "", rest)
      inner = rest; sub(/\).*/, "", inner)
      n = split(inner, arr, /[[:space:]]+/)
      keep = ""
      for (i = 1; i <= n; i++) {
        tok = arr[i]
        if (tok == "" || tok == "nouveau") continue
        skip = 0
        for (j = 1; j <= nmods; j++) if (tok == order[j]) skip = 1
        if (!skip) keep = keep (keep == "" ? "" : " ") tok
      }
      mods = ""
      for (j = 1; j <= nmods; j++) mods = mods (mods == "" ? "" : " ") order[j]
      if (keep != "") mods = mods " " keep
      suffix = rest; sub(/^[^\)]*\)/, ")", suffix)
      print prefix "(" mods suffix
      next
    }
    /^[[:space:]]*HOOKS=/ && !done && !printed {
      print "MODULES=(nvidia nvidia_modeset nvidia_uvm nvidia_drm)"
      printed = 1
    }
    { print }
    END {
      if (!done && !printed) print "MODULES=(nvidia nvidia_modeset nvidia_uvm nvidia_drm)"
    }
  ' "$conf" > "$tmp"
  if ! bash -n "$tmp" 2>/dev/null; then
    warn "generated mkinitcpio.conf failed syntax check — leaving $conf unchanged"
    rm -f "$tmp"
    return 1
  fi
  apply_file_if_changed "$tmp" "$conf" 0644 "mkinitcpio early KMS modules"
}

ensure_grub_cmdline() {
  local grub_default=/etc/default/grub
  [ -f "$grub_default" ] || return 0
  local tmp; tmp="$(mktemp)"
  awk '
    BEGIN { done = 0 }
    /^[[:space:]]*GRUB_CMDLINE_LINUX_DEFAULT=/ && !done {
      done = 1
      if ($0 !~ /nvidia[_-]drm\.modeset=1/) {
        if ($0 ~ /"[[:space:]]*$/) {
          sub(/"[[:space:]]*$/, " nvidia_drm.modeset=1\"")
        } else if ($0 ~ /\047[[:space:]]*$/) {
          sub(/\047[[:space:]]*$/, " nvidia_drm.modeset=1\047")
        } else {
          $0 = $0 " nvidia_drm.modeset=1"
        }
      }
    }
    { print }
    END { if (!done) print "GRUB_CMDLINE_LINUX_DEFAULT=\"nvidia_drm.modeset=1\"" }
  ' "$grub_default" > "$tmp"
  if ! bash -n "$tmp" 2>/dev/null; then
    warn "generated /etc/default/grub failed syntax check — leaving it unchanged"
    rm -f "$tmp"
    return 1
  fi
  apply_file_if_changed "$tmp" "$grub_default" 0644 "GRUB kernel command line"
  if is_dry; then
    info "[dry-run] would regenerate /boot/grub/grub.cfg with nvidia_drm.modeset=1"
    return 0
  fi
  if have grub-mkconfig; then
    local out; out="$(mktemp)"
    if grub-mkconfig -o "$out" >/dev/null 2>&1; then
      if have grub-script-check && ! grub-script-check "$out" >/dev/null 2>&1; then
        warn "grub-script-check rejected the generated config — existing /boot/grub/grub.cfg kept"
      elif [ -f /boot/grub/grub.cfg ] && cmp -s "$out" /boot/grub/grub.cfg; then
        info "GRUB config already up to date"
      else
        backup_file_once /boot/grub/grub.cfg
        install -D -m 0644 -o root -g root "$out" /boot/grub/grub.cfg
        ok "GRUB config regenerated with nvidia_drm.modeset=1"
      fi
    else
      warn "grub-mkconfig failed — existing /boot/grub/grub.cfg kept; run it manually before reboot"
    fi
    rm -f "$out"
  else
    warn "grub-mkconfig not found — run grub-mkconfig -o /boot/grub/grub.cfg before reboot"
  fi
}

ensure_systemd_boot_cmdline() {
  local dir found=0 f tmp
  for dir in /boot/loader/entries /efi/loader/entries /boot/efi/loader/entries; do
    [ -d "$dir" ] || continue
    for f in "$dir"/*.conf; do
      [ -e "$f" ] || continue
      found=1
      tmp="$(mktemp)"
      awk '
        BEGIN { done = 0 }
        /^[[:space:]]*options[[:space:]]+/ && !done {
          done = 1
          if ($0 !~ /nvidia[_-]drm\.modeset=1/) $0 = $0 " nvidia_drm.modeset=1"
        }
        { print }
        END { if (!done) print "options nvidia_drm.modeset=1" }
      ' "$f" > "$tmp"
      apply_file_if_changed "$tmp" "$f" 0644 "systemd-boot entry $(basename "$f")"
    done
  done
  if [ "$found" = "1" ]; then
    ok "systemd-boot entries include nvidia_drm.modeset=1"
  else
    warn "systemd-boot detected but no loader entries found — add nvidia_drm.modeset=1 manually"
  fi
}

ensure_nvidia_boot_cmdline() {
  local found=0
  if [ -d /boot/loader/entries ] || [ -d /efi/loader/entries ] || [ -d /boot/efi/loader/entries ]; then
    found=1
    ensure_systemd_boot_cmdline
  fi
  if [ -f /etc/default/grub ]; then
    found=1
    ensure_grub_cmdline
  fi
  if [ "$found" = "1" ]; then
    NVIDIA_BOOTLOADER_FOUND=1
  else
    warn "no systemd-boot/GRUB config found — add nvidia_drm.modeset=1 to the kernel command line manually"
  fi
}

if [ -n "$MOCK_GPU_TYPE" ]; then
  warn "mock GPU mode: skipping real driver installation (drivers are faked)"
  if is_dry && [ "${MOCK_GPU_TYPE^^}" = "NVIDIA" ]; then
    info "[dry-run] mock GPU mode: skipping real dkms status check"
  fi
elif [ "$GPU_VENDOR" = "NVIDIA" ]; then
  # Prefer an already-installed driver package; otherwise prefer the open
  # kernel module (nvidia-open-dkms) for modern NVIDIA GPUs. Fall back to
  # nvidia-dkms only when a repo does not carry nvidia-open-dkms.
  if pacman -Q nvidia-open-dkms >/dev/null 2>&1; then
    _nvidia_pkg="nvidia-open-dkms"
  elif pacman -Q nvidia-dkms >/dev/null 2>&1; then
    _nvidia_pkg="nvidia-dkms"
  elif pacman -Si nvidia-open-dkms >/dev/null 2>&1; then
    _nvidia_pkg="nvidia-open-dkms"
  elif pacman -Si nvidia-dkms >/dev/null 2>&1; then
    _nvidia_pkg="nvidia-dkms"
  else
    _nvidia_pkg="nvidia-open-dkms"
  fi
  log "NVIDIA driver ($_nvidia_pkg) + CUDA (kernel: ${KERNEL_PKGS[*]}; headers: $HEADERS)"
  _nvidia_preinstalled=0
  pacman -Q "$_nvidia_pkg" >/dev/null 2>&1 && _nvidia_preinstalled=1
  require_pacman_unlocked
  for _req_pkg in dkms "${KERNEL_PKGS[@]}" "${HEADERS_PKGS[@]}" "$_nvidia_pkg"; do
    if ! pacman -Q "$_req_pkg" >/dev/null 2>&1 && ! pacman -Si "$_req_pkg" >/dev/null 2>&1; then
      die "ไม่พบแพ็กเกจที่จำเป็น $_req_pkg ใน official repo — ตรวจ /etc/pacman.conf และรัน pacman -Syu ก่อน"
    fi
  done
  unset _req_pkg
  _nvidia_tx=(dkms "${KERNEL_PKGS[@]}" "${HEADERS_PKGS[@]}" "$_nvidia_pkg")
  for _opt_pkg in nvidia-utils nvidia-settings cuda; do
    if pacman -Si "$_opt_pkg" >/dev/null 2>&1 || pacman -Q "$_opt_pkg" >/dev/null 2>&1; then
      _nvidia_tx+=("$_opt_pkg")
    else
      warn "package not in official repos, skipping: $_opt_pkg"
    fi
  done
  unset _opt_pkg
  # One -Syu transaction: kernel + headers + nvidia-open-dkms always move
  # together with the rest of the system (no partial upgrade, no -Sy).
  run pacman -Syu --needed --noconfirm "${_nvidia_tx[@]}"
  unset _nvidia_tx
  [ "$_nvidia_preinstalled" = "1" ] || NVIDIA_REBOOT_NEEDED=1
  unset _nvidia_preinstalled
  for _header_pkg in "${HEADERS_PKGS[@]}"; do
    pacman -Q "$_header_pkg" >/dev/null 2>&1 || warn "kernel headers missing: $_header_pkg — nvidia-dkms may fail to build"
  done
  unset _header_pkg
  if ! pacman -Q "$_nvidia_pkg" >/dev/null 2>&1; then
    if is_dry; then
      warn "$_nvidia_pkg is not installed yet (dry-run)"
    else
      die "$_nvidia_pkg ยังไม่ถูกติดตั้งหลัง pacman -Syu — ตรวจสอบ output ด้านบนและติดตั้งก่อน ห้ามรีบูต"
    fi
  fi
  # Verify the single transaction left kernel + headers aligned. A mismatch
  # means nvidia-open-dkms cannot build for the new kernel; never allow a
  # reboot in that state.
  if ! is_dry; then
    for _i in "${!KERNEL_PKGS[@]}"; do
      _st="$(kernel_header_status "${KERNEL_PKGS[$_i]}" "${HEADERS_PKGS[$_i]}")" && _rc=0 || _rc=$?
      if [ "$_rc" -ne 0 ]; then
        warn "หลังอัปเดต kernel/headers ไม่ตรงกันหรือ headers หาย: ${KERNEL_PKGS[$_i]} / ${HEADERS_PKGS[$_i]} ($_st)"
        warn "ห้ามรีบูต (DO NOT REBOOT) — แก้ด้วย: sudo pacman -Syu --needed ${KERNEL_PKGS[*]} ${HEADERS_PKGS[*]}"
        die "kernel/headers ไม่พร้อม — ห้ามรีบูต"
      fi
    done
    unset _i _st _rc
  fi
  mapfile -t _kernels < <(installed_kernel_versions | sort -u)
  info "kernels for DKMS: ${_kernels[*]}"
  if ! ensure_nvidia_dkms_built "$_nvidia_pkg" "${_kernels[@]}"; then
    die "NVIDIA DKMS ไม่พร้อม — ห้ามรีบูต (DO NOT REBOOT) จนกว่า dkms status และ mkinitcpio -P จะผ่านสะอาด"
  fi
  unset _kernels
  unset _nvidia_pkg
  if is_dry; then
    info "[dry-run] would blacklist nouveau and set nvidia_drm.modeset=1 in /etc/modprobe.d"
    info "[dry-run] would add nvidia early KMS modules to /etc/mkinitcpio.conf and run mkinitcpio -P"
    info "[dry-run] would update systemd-boot/GRUB kernel cmdline and modprobe nvidia modules"
  else
    ensure_nouveau_blacklist
    ensure_nvidia_modprobe
    modules_load="$(mktemp)"
    printf 'nvidia\nnvidia_modeset\nnvidia_uvm\nnvidia_drm\n' > "$modules_load"
    apply_file_if_changed "$modules_load" /etc/modules-load.d/nvidia.conf 0644 "NVIDIA modules-load"
    if ensure_mkinitcpio_modules; then
      if have mkinitcpio; then
        _mk_log="$(mktemp)"
        _mk_rc=0
        run mkinitcpio -P >"$_mk_log" 2>&1 || _mk_rc=$?
        cat "$_mk_log"
        if [ "$_mk_rc" -ne 0 ] || mkinitcpio_log_has_missing_nvidia "$_mk_log"; then
          rm -f "$_mk_log"
          warn "mkinitcpio -P ล้มเหลวหรือพบ ERROR: module not found: 'nvidia'"
          warn "ห้ามรีบูต (DO NOT REBOOT) จนกว่า 'sudo dkms status' แสดง installed และ 'sudo mkinitcpio -P' ผ่านสะอาด"
          die "mkinitcpio -P ไม่ผ่าน — ห้ามรีบูต"
        fi
        rm -f "$_mk_log"
        ok "initramfs rebuilt with NVIDIA early KMS modules"
      else
        warn "mkinitcpio not found — cannot rebuild the initramfs automatically"
        warn "ห้ามรีบูต (DO NOT REBOOT) จนกว่าจะติดตั้ง mkinitcpio และรัน sudo mkinitcpio -P ผ่านสะอาด"
        die "mkinitcpio not found — ห้ามรีบูต"
      fi
    else
      warn "mkinitcpio.conf was not updated — skipping mkinitcpio -P; fix /etc/mkinitcpio.conf before rebooting"
      die "mkinitcpio.conf ไม่พร้อม — ห้ามรีบูต"
    fi
    ensure_nvidia_boot_cmdline
    modprobe nvidia 2>/dev/null || warn "modprobe nvidia failed (reboot required after install)"
    modprobe nvidia_uvm 2>/dev/null || true
    modprobe nvidia_modeset 2>/dev/null || true
    modprobe nvidia_drm 2>/dev/null || true
    if command -v nvidia-smi >/dev/null 2>&1; then
      nvidia-smi --query-gpu=name,driver_version --format=csv,noheader || warn "nvidia-smi not responding yet (reboot may be needed)"
    fi
  fi
  [ "$NVIDIA_CONFIG_CHANGED" = "1" ] && NVIDIA_REBOOT_NEEDED=1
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
  if [ "$AMD_BACKEND" = "rocm" ]; then
    log "AMD/ROCm userspace (ROCm selected)"
    pac_install mesa vulkan-radeon libva-mesa-driver libva-utils
    aur_install rocm-hip-sdk || warn "rocm-hip-sdk unavailable — llama.cpp HIP build may be skipped"
  else
    log "AMD/Vulkan userspace (Vulkan default)"
    pac_install mesa vulkan-radeon vulkan-icd-loader vulkan-headers shaderc \
      vulkan-tools libva-mesa-driver libva-utils
  fi
elif [ "$GPU_VENDOR" = "INTEL" ]; then
  log "Intel graphics userspace"
  pac_install mesa vulkan-intel intel-media-driver
else
  warn "no supported GPU detected — CPU-only stack"
fi

# i2c access for OpenRGB (Intel SMBus/RGB controllers). Also adds the target
# user to the i2c group so the dashboard can control RGB without Permission denied.
section "i2c module (OpenRGB)"
ensure_i2c_openrgb_ready

# Hybrid / multi-GPU systems (e.g. Intel iGPU + NVIDIA dGPU): install userspace
# for every other GPU vendor present so switching/display keeps working.
if [ -z "$MOCK_GPU_TYPE" ]; then
  _all_gpu_pci="$(gpu_lspci)"
  if [ "$GPU_VENDOR" != "INTEL" ] && printf '%s' "$_all_gpu_pci" | grep -qi 'intel'; then
    log "Intel graphics userspace (secondary GPU)"
    pac_install mesa vulkan-intel intel-media-driver
  fi
  if [ "$GPU_VENDOR" != "AMD" ] && gpu_text_is_amd "$_all_gpu_pci"; then
    log "AMD graphics userspace (secondary GPU)"
    pac_install mesa vulkan-radeon vulkan-icd-loader libva-mesa-driver libva-utils
  fi
  unset _all_gpu_pci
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
pac_install openssh
if [ "$NVIDIA_REBOOT_NEEDED" = "1" ] || [ "$NVIDIA_MKINITCPIO_FAILED" = "1" ]; then
  if [ "$NVIDIA_REBOOT_NEEDED" = "1" ]; then
    warn "NVIDIA driver/early-KMS setup changed — REBOOT RECOMMENDED (this installer will not reboot automatically)."
  fi
  warn "Before rebooting, confirm the bootloader entry includes nvidia_drm.modeset=1 and mkinitcpio completed successfully."
  if [ "$NVIDIA_MKINITCPIO_FAILED" = "1" ]; then
    warn "mkinitcpio -P failed or was skipped — run 'sudo mkinitcpio -P' and fix any errors BEFORE rebooting."
  fi
  warn "After reboot check: cat /proc/cmdline | grep nvidia_drm.modeset=1; lsmod | grep nvidia; nvidia-smi"
  warn "If the screen stays black, boot an older kernel or add nomodeset temporarily, then inspect: journalctl -b -1 -u systemd-modules-load"
fi
ok "stage 02 complete"

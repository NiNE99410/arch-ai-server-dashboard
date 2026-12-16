#!/usr/bin/env bash
# Stage 04 — headless networking: sshd, Tailscale, no display manager.
set -euo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"
require_root

section "04 · network + headless"

# --- sshd -----------------------------------------------------------------
pac_install openssh
if [ -f /etc/ssh/sshd_config ]; then
  run sshd -t || die "sshd config test failed — fix /etc/ssh/sshd_config"
fi
enable_now sshd.service
ok "sshd enabled"

# --- tailscale ------------------------------------------------------------
pac_install tailscale
enable_now tailscaled.service
if have tailscale; then
  if [ -n "${TAILSCALE_AUTHKEY:-}" ]; then
    log "joining tailnet (hostname=${TAILSCALE_HOSTNAME:-$(hostname)})"
    if is_dry; then
      info "[dry-run] tailscale up --authkey=*** --ssh"
    else
      tailscale up --authkey "$TAILSCALE_AUTHKEY" \
        --hostname "${TAILSCALE_HOSTNAME:-$(hostname)}" --ssh --accept-routes || \
        warn "tailscale up failed — run 'sudo tailscale up' manually"
    fi
  else
    info "TAILSCALE_AUTHKEY not set — join later with: sudo tailscale up --ssh"
  fi
  is_dry || info "tailscale ip: $(tailscale ip -4 2>/dev/null | head -1 || echo '<not connected>')"
fi

# --- network manager ------------------------------------------------------
if svc_exists NetworkManager.service; then
  enable_now NetworkManager.service
fi

# --- display manager off --------------------------------------------------
section "disable display manager"
DM_FOUND=""
for dm in sddm.service gdm.service lightdm.service ly.service greetd.service; do
  if svc_exists "$dm"; then
    DM_FOUND="$dm"
    run systemctl disable "$dm" || true
    info "disabled: $dm"
  fi
done
[ -n "$DM_FOUND" ] || info "no display manager installed"

PREV_FILE="$INSTALL_DIR/previous-default-target.txt"
if [ -s "$PREV_FILE" ]; then
  PREV_TARGET="$(head -1 "$PREV_FILE")"
else
  PREV_TARGET="$(state_get PREVIOUS_TARGET "$(systemctl get-default)")"
  # Already headless? remember graphical.target so it can be reverted.
  if [ "$PREV_TARGET" = "multi-user.target" ] || [ "$PREV_TARGET" = "unknown" ]; then
    PREV_TARGET="graphical.target"
  fi
fi
if ! is_dry; then
  printf '%s\n' "$PREV_TARGET" > "$INSTALL_DIR/previous-default-target.txt"
  chown "$TARGET_USER:$TARGET_GROUP" "$INSTALL_DIR/previous-default-target.txt" 2>/dev/null || true
fi
run systemctl set-default multi-user.target
ok "default target: multi-user.target (previous: $PREV_TARGET)"

# --- optional firewall ----------------------------------------------------
if have firewall-cmd && systemctl is-active --quiet firewalld; then
  log "firewalld detected — opening dashboard ports on tailscale0"
  run firewall-cmd --permanent --zone=trusted --add-interface=tailscale0 || true
  for port in 22/tcp 3000/tcp 3001/tcp 1234/tcp 8188/tcp; do
    run firewall-cmd --permanent --add-port="$port" || true
  done
  run firewall-cmd --reload || true
fi

section "04 summary"
printf '    sshd       : %s / %s\n' "$(systemctl is-enabled sshd 2>/dev/null || echo -)" "$(systemctl is-active sshd 2>/dev/null || echo -)"
printf '    tailscaled : %s / %s\n' "$(systemctl is-enabled tailscaled 2>/dev/null || echo -)" "$(systemctl is-active tailscaled 2>/dev/null || echo -)"
printf '    target     : %s\n' "$(systemctl get-default)"
ok "stage 04 complete"

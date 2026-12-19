#!/usr/bin/env bash
# Stage 04 — headless networking: sshd, Tailscale, no display manager.
set -euo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"
require_root

section "04 · network + headless"

# --- sshd -----------------------------------------------------------------
pac_install openssh
if [ -f /etc/ssh/sshd_config ]; then
  # Fresh Arch installs have no SSH host keys until sshd starts once. Generate
  # any missing keys idempotently before validating the config, otherwise
  # `sshd -t` fails with "no hostkeys available".
  if is_dry; then
    info "[dry-run] would run ssh-keygen -A (create missing SSH host keys)"
  else
    run ssh-keygen -A || die "could not generate SSH host keys (ssh-keygen -A)"
  fi
  run sshd -t || die "sshd config test failed — fix /etc/ssh/sshd_config"
fi
enable_now sshd.service
ok "sshd enabled"

# --- tailscale (optional) -------------------------------------------------
# Only installed/enabled when explicitly selected (--with-tailscale or
# INSTALL_TAILSCALE=1). Users can still sign in later from the Dashboard's
# Tailscale tab; the operator is set so the dashboard user needs no sudo.
if [ "${INSTALL_TAILSCALE:-0}" = "1" ]; then
  section "tailscale (optional)"
  pac_install tailscale
  enable_now tailscaled.service
  TS_OK=0
  if have tailscale; then
    TS_OK=1
  elif is_dry; then
    TS_OK=1
  fi
  if [ "$TS_OK" = "1" ]; then
    if is_dry; then
      info "[dry-run] tailscale set --operator=$TARGET_USER"
    else
      TS_OP_OK=0
      for _try in 1 2 3 4 5; do
        if tailscale set --operator="$TARGET_USER" >/dev/null 2>&1; then
          TS_OP_OK=1
          break
        fi
        sleep 1
      done
      if [ "$TS_OP_OK" = "1" ]; then
        ok "tailscale operator: $TARGET_USER (Dashboard can sign in without sudo)"
      else
        warn "could not set tailscale operator — run: sudo tailscale set --operator=$TARGET_USER"
      fi
    fi
    if [ -n "${TAILSCALE_AUTHKEY:-}" ]; then
      log "joining tailnet (hostname=${TAILSCALE_HOSTNAME:-$(hostname)})"
      if is_dry; then
        info "[dry-run] tailscale up --authkey=*** --hostname=${TAILSCALE_HOSTNAME:-$(hostname)} --ssh --accept-routes"
      else
        tailscale up --authkey "$TAILSCALE_AUTHKEY" \
          --hostname "${TAILSCALE_HOSTNAME:-$(hostname)}" --ssh --accept-routes || \
          warn "tailscale up failed — sign in at Dashboard → Tailscale or run 'sudo tailscale up' manually"
      fi
    else
      info "TAILSCALE_AUTHKEY not set — sign in later at Dashboard → Tailscale (or run: sudo tailscale up --ssh)"
    fi
    is_dry || info "tailscale ip: $(tailscale ip -4 2>/dev/null | head -1 || echo '<not connected>')"
  elif ! is_dry; then
    warn "tailscale binary missing after package install"
  fi
else
  info "Tailscale skipped (optional) — enable with --with-tailscale / INSTALL_TAILSCALE=1"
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
if [ "${INSTALL_TAILSCALE:-0}" = "1" ]; then
  printf '    tailscaled : %s / %s\n' "$(systemctl is-enabled tailscaled 2>/dev/null || echo -)" "$(systemctl is-active tailscaled 2>/dev/null || echo -)"
else
  printf '    tailscaled : skipped (optional)\n'
fi
printf '    target     : %s\n' "$(systemctl get-default)"
ok "stage 04 complete"

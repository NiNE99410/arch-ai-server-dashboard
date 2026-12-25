#!/usr/bin/env bash
# Install/update the Cloudflare Tunnel token from a dashboard temp file.
#
#   sudo bash scripts/set-cloudflare-token.sh <token-file> [target-token-file]
#
# The token is passed through a 0600 file (not argv/env) so it never appears
# in the process list or dashboard logs. Writes /etc/cloudflared/token (0600),
# creates cloudflared.service if missing, then enables/restarts the tunnel.
set -euo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"
require_root

TOKEN_SRC="${1:-}"
TOKEN_FILE="${2:-${CLOUDFLARE_TOKEN_FILE:-/etc/cloudflared/token}}"
[ -n "$TOKEN_SRC" ] && [ -r "$TOKEN_SRC" ] || die "token input file is missing or unreadable"
[ -n "$TOKEN_FILE" ] || die "token destination path is empty"

TOKEN="$(tr -d '\r\n' < "$TOKEN_SRC")"
[ -n "$TOKEN" ] || die "token is empty"

TOKEN_DIR="$(dirname "$TOKEN_FILE")"
if [ "$TOKEN_DIR" = "/etc/cloudflared" ]; then
  install -d -m 700 "$TOKEN_DIR"
elif [ ! -d "$TOKEN_DIR" ]; then
  install -d -m 700 "$TOKEN_DIR"
fi

tmp_token="$(mktemp "${TOKEN_DIR}/.token.XXXXXX")"
trap 'rm -f "$tmp_token"' EXIT
chmod 600 "$tmp_token"
chown root:root "$tmp_token" 2>/dev/null || true
printf '%s\n' "$TOKEN" > "$tmp_token"
mv -f "$tmp_token" "$TOKEN_FILE"
trap - EXIT
unset TOKEN
ok "Cloudflare tunnel token saved: $TOKEN_FILE (0600)"

BIN="${CLOUDFLARED_BIN:-}"
if [ -z "$BIN" ] || [ ! -x "$BIN" ]; then
  if [ -x /usr/bin/cloudflared ]; then
    BIN=/usr/bin/cloudflared
  elif [ -x /usr/local/bin/cloudflared ]; then
    BIN=/usr/local/bin/cloudflared
  else
    BIN="$(command -v cloudflared 2>/dev/null || true)"
  fi
fi
if [ -z "$BIN" ] || [ ! -x "$BIN" ]; then
  warn "cloudflared is not installed yet — token saved; install the Cloudflare component to start the tunnel"
  exit 0
fi

cloudflared_ensure_unit "$BIN" "$TOKEN_FILE"

if ! systemctl enable cloudflared.service >/dev/null 2>&1; then
  warn "could not enable cloudflared.service"
fi
if ! run systemctl restart cloudflared.service; then
  warn "could not start cloudflared.service"
  journalctl -u cloudflared.service -n 30 --no-pager >&2 || true
  exit 1
fi
sleep 2
if systemctl is-active --quiet cloudflared.service; then
  ok "cloudflared.service is active"
else
  warn "cloudflared.service did not stay active"
  journalctl -u cloudflared.service -n 30 --no-pager >&2 || true
  exit 1
fi

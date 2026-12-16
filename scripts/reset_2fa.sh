#!/usr/bin/env bash
# Reset the dashboard admin password and clear 2FA / sessions.
#
#   sudo bash scripts/reset_2fa.sh                 # new random password, 2FA cleared
#   sudo bash scripts/reset_2fa.sh --password 'MyNewPass123'
#   sudo bash scripts/reset_2fa.sh --wipe          # delete account -> /setup wizard again
#
# Options:
#   --user USER        dashboard Linux user (default: invoking sudo user)
#   --password PW      use this password instead of a random one
#   --wipe             remove admin.json + totp.json + session-secret
#   --no-restart       do not restart the dashboard service
set -euo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"
require_root

PASSWORD=""
WIPE=0
RESTART=1
while [ $# -gt 0 ]; do
  case "$1" in
    --user) DASHBOARD_USER="$2"; shift 2 ;;
    --password) PASSWORD="$2"; shift 2 ;;
    --wipe) WIPE=1; shift ;;
    --no-restart) RESTART=0; shift ;;
    -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
    *) die "unknown option: $1" ;;
  esac
done
TARGET_USER="${DASHBOARD_USER:-${SUDO_USER:-}}"
[ -n "$TARGET_USER" ] || die "cannot determine dashboard user — pass --user NAME"
TARGET_HOME="$(getent passwd "$TARGET_USER" | cut -d: -f6)"
STATE_DIR="${DASHBOARD_STATE:-$INSTALL_DIR/dashboard/state}"
ADMIN_FILE="$STATE_DIR/admin.json"
TOTP_FILE="$STATE_DIR/totp.json"
SESSION_FILE="$STATE_DIR/session-secret"

[ -d "$STATE_DIR" ] || die "state dir not found: $STATE_DIR"

section "reset dashboard auth ($TARGET_USER)"
info "state dir: $STATE_DIR"

if [ "$WIPE" = "1" ]; then
  rm -f "$ADMIN_FILE" "$TOTP_FILE" "$SESSION_FILE"
  ok "removed admin.json / totp.json / session-secret — /setup wizard is active again"
else
  GENERATED=0
  if [ -z "$PASSWORD" ]; then
    PASSWORD="$(openssl rand -base64 12 | tr -d '/+=' | head -c 16)"
    GENERATED=1
  fi
  PBKDF2_ITERATIONS="${PBKDF2_ITERATIONS:-210000}" python3 - "$ADMIN_FILE" "$PASSWORD" <<'PY'
import base64, hashlib, json, os, secrets, sys, time

path, password = sys.argv[1], sys.argv[2]
iters = int(os.environ.get("PBKDF2_ITERATIONS", "210000"))
salt = secrets.token_bytes(16)
digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iters)
b64 = lambda b: base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")

try:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        data = {}
except Exception:
    data = {}

data.setdefault("username", "admin")
data["password_hash"] = f"pbkdf2_sha256${iters}${b64(salt)}${b64(digest)}"
data["totp"] = {"enabled": False, "secret": "", "pending_secret": "", "recovery_hashes": []}
data["setup_pending"] = False
data["version"] = 1
data["updated_at"] = time.time()
tmp = path + ".tmp"
with open(tmp, "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)
    f.write("\n")
os.chmod(tmp, 0o600)
os.replace(tmp, path)
print("  admin username:", data["username"])
PY
  rm -f "$TOTP_FILE" "$SESSION_FILE"
  chown "$TARGET_USER:$(id -gn "$TARGET_USER")" "$ADMIN_FILE" 2>/dev/null || true
  chmod 600 "$ADMIN_FILE"
  ok "password reset, 2FA cleared, sessions invalidated"
  if [ "$GENERATED" = "1" ]; then
    printf '\n    new password: %s\n    store it now — it is not shown again.\n\n' "$PASSWORD"
  fi
fi

if [ "$RESTART" = "1" ]; then
  UID_T="$(id -u "$TARGET_USER")"
  if [ -d "/run/user/$UID_T" ]; then
    runuser -u "$TARGET_USER" -- env \
      HOME="$TARGET_HOME" \
      XDG_RUNTIME_DIR="/run/user/$UID_T" \
      DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$UID_T/bus" \
      systemctl --user restart lmstudio-dashboard.service && \
      ok "dashboard restarted" || warn "restart failed — run manually: systemctl --user restart lmstudio-dashboard"
  else
    warn "no user session bus for $TARGET_USER — restart the dashboard manually"
  fi
fi

if [ "$WIPE" = "1" ]; then
  echo "Next: open http://<host>:3001/setup and create a new admin account (2FA QR shown)."
else
  echo "Next: open http://<host>:3001/login and sign in with the new password."
fi

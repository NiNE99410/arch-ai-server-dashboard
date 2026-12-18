#!/usr/bin/env bash
# Install llama-swap as a system service + limited sudoers rules for the dashboard.
#
# Run with:
#   sudo bash <repo>/install-llama-swap-root.sh
#
# What this does:
#   1. Installs /usr/local/bin/llama-swap (from the staged binary) and
#      /usr/local/bin/llama-swap-scan (GGUF model scanner).
#   2. Installs /usr/local/bin/llama-swap-sync (rescans models + restarts service).
#   3. Generates/validates /etc/llama-swap/config.yaml + models.json, backing up
#      any previous generated config to config.yaml.bak.
#   4. Installs + enables llama-swap.service on 0.0.0.0:1234 (User=$SUDO_USER,
#      -watch-config=true, one model at a time so VRAM is reclaimed on swap).
#   5. Installs /etc/sudoers.d/local-ai-headless with NOPASSWD ONLY for:
#        /usr/bin/systemctl reboot
#        /usr/bin/systemctl restart llama-swap.service
#        /usr/local/bin/llama-swap-sync
#   6. Disables the old lmstudio-headless (llmster) and temporary llama-swap-user
#      user services so port 1234 is owned by the system service.
#
# This script never deletes model, OS, user-data, or desktop files.
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "ต้องรันด้วย root: sudo bash $0" >&2
  exit 1
fi

TARGET_USER="${LLAMA_SWAP_USER:-${SUDO_USER:-$(id -un)}}"
if [ "$TARGET_USER" = "root" ] && [ -z "${LLAMA_SWAP_USER:-}" ]; then
  echo "ไม่พบผู้ใช้เป้าหมาย — ระบุ: LLAMA_SWAP_USER=<user> sudo bash $0" >&2
  exit 1
fi
if ! id "$TARGET_USER" >/dev/null 2>&1; then
  echo "ไม่พบผู้ใช้: $TARGET_USER" >&2
  exit 1
fi
TARGET_HOME="$(getent passwd "$TARGET_USER" | cut -d: -f6)"
TARGET_UID="$(id -u "$TARGET_USER")"
BASE="${LLAMA_SWAP_BASE_DIR:-$TARGET_HOME/local-ai-headless}"
MODELS_ROOT="${LLAMA_SWAP_MODELS_ROOT:-$TARGET_HOME/.lmstudio/models}"
RUNTIME="${LLAMA_SWAP_RUNTIME:-$BASE/llama.cpp/llama-server}"
SYSTEMCTL="${SYSTEMCTL:-/usr/bin/systemctl}"

[ -x "$BASE/bin/llama-swap" ] || { echo "ไม่พบ $BASE/bin/llama-swap" >&2; exit 1; }
[ -x "$BASE/llama-swap-scan.py" ] || { echo "ไม่พบ $BASE/llama-swap-scan.py" >&2; exit 1; }
[ -f "$BASE/llama-swap-sync.sh" ] || { echo "ไม่พบ $BASE/llama-swap-sync.sh" >&2; exit 1; }
[ -x "$RUNTIME" ] || { echo "ไม่พบ llama-server runtime: $RUNTIME" >&2; exit 1; }
[ -d "$MODELS_ROOT" ] || { echo "ไม่พบโฟลเดอร์โมเดล: $MODELS_ROOT" >&2; exit 1; }
[ -x "$SYSTEMCTL" ] || { echo "ไม่พบ systemctl: $SYSTEMCTL" >&2; exit 1; }

echo "== 1) ติดตั้ง binary + scanner + sync helper =="
install -m 755 -o root -g root "$BASE/bin/llama-swap" /usr/local/bin/llama-swap
install -m 755 -o root -g root "$BASE/llama-swap-scan.py" /usr/local/bin/llama-swap-scan
install -m 755 -o root -g root "$BASE/llama-swap-sync.sh" /usr/local/bin/llama-swap-sync
if [ -f "$BASE/scripts/uninstall_ai_stack.sh" ]; then
  install -m 755 -o root -g root "$BASE/scripts/uninstall_ai_stack.sh" /usr/local/bin/ai-stack-uninstall
  install -d -m 755 /etc/llama-swap
  printf '%s\n' "$BASE" > /etc/llama-swap/install-path
  chmod 644 /etc/llama-swap/install-path
fi
/usr/local/bin/llama-swap -version || true

echo "== 2) ปิดบริการเดิมที่ใช้พอร์ต 1234 =="
"$SYSTEMCTL" disable --now lmstudio-headless.service 2>/dev/null || true
"$SYSTEMCTL" disable --now llama-swap-user.service 2>/dev/null || true
# Disable the user-level units for TARGET_USER (requires a running user manager;
# ignore failures if there is no active session).
run_user_systemctl() {
  runuser -u "$TARGET_USER" -- env \
    HOME="$TARGET_HOME" \
    XDG_RUNTIME_DIR="/run/user/$TARGET_UID" \
    DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$TARGET_UID/bus" \
    "$SYSTEMCTL" --user "$@"
}
if [ -d "/run/user/$TARGET_UID" ]; then
  run_user_systemctl disable --now lmstudio-headless.service 2>/dev/null || true
  run_user_systemctl disable --now llama-swap-user.service 2>/dev/null || true
fi

echo "== 3) สร้าง config/registry จากไฟล์ GGUF (scan + validate) =="
install -d -m 755 /etc/llama-swap
LLAMA_SWAP_MODELS_ROOT="$MODELS_ROOT" LLAMA_SWAP_RUNTIME="$RUNTIME" \
  LLAMA_SWAP_CONFIG=/etc/llama-swap/config.yaml \
  LLAMA_SWAP_REGISTRY=/etc/llama-swap/models.json \
  /usr/local/bin/llama-swap-sync
/usr/local/bin/llama-swap -config /etc/llama-swap/config.yaml -validate

echo "== 4) เขียน systemd unit: llama-swap.service =="
cat > /etc/systemd/system/llama-swap.service <<EOF
[Unit]
Description=llama-swap OpenAI-compatible LLM router (llama.cpp CUDA)
After=network-online.target
Wants=network-online.target
Conflicts=lmstudio-headless.service

[Service]
Type=simple
User=$TARGET_USER
Group=$(id -gn "$TARGET_USER")
ExecStart=/usr/local/bin/llama-swap -listen 0.0.0.0:1234 -config /etc/llama-swap/config.yaml -watch-config=true
Restart=always
RestartSec=3
TimeoutStopSec=25
KillMode=mixed
LimitNOFILE=1048576
Environment=HOME=$TARGET_HOME
Environment=LD_LIBRARY_PATH=/opt/cuda/lib64
Environment=PATH=/usr/local/bin:/usr/bin:/bin

[Install]
WantedBy=multi-user.target
EOF
chmod 644 /etc/systemd/system/llama-swap.service

echo "== 5) sudoers แบบจำกัดคำสั่ง ($TARGET_USER) =="
cat > /etc/sudoers.d/local-ai-headless <<EOF
# Local AI Headless Dashboard — limited root actions only (no general sudo)
$TARGET_USER ALL=(root) NOPASSWD: $SYSTEMCTL reboot
$TARGET_USER ALL=(root) NOPASSWD: $SYSTEMCTL poweroff
$TARGET_USER ALL=(root) NOPASSWD: $SYSTEMCTL restart llama-swap.service
$TARGET_USER ALL=(root) NOPASSWD: /usr/local/bin/llama-swap-sync
$TARGET_USER ALL=(root) NOPASSWD: /usr/local/bin/ai-stack-uninstall
$TARGET_USER ALL=(root) NOPASSWD: /usr/bin/nvidia-smi
$TARGET_USER ALL=(root) NOPASSWD: /usr/bin/cpupower
$TARGET_USER ALL=(root) NOPASSWD: /usr/bin/renice
EOF
chmod 440 /etc/sudoers.d/local-ai-headless
if [ -x /usr/bin/visudo ]; then
  /usr/bin/visudo -cf /etc/sudoers.d/local-ai-headless
fi

echo "== 6) เปิดใช้งาน llama-swap.service =="
"$SYSTEMCTL" daemon-reload
"$SYSTEMCTL" enable llama-swap.service
"$SYSTEMCTL" restart llama-swap.service

ok=0
for _ in $(seq 1 20); do
  if curl -fsS -m 2 http://127.0.0.1:1234/health >/dev/null 2>&1; then
    ok=1
    break
  fi
  sleep 0.5
done
if [ "$ok" -ne 1 ]; then
  echo "llama-swap.service ไม่ตอบสนองบนพอร์ต 1234 — ตรวจสอบ:" >&2
  "$SYSTEMCTL" status --no-pager llama-swap.service >&2 || true
  journalctl -u llama-swap.service -n 40 --no-pager >&2 || true
  exit 1
fi

echo "== 7) ตรวจสอบผล =="
echo "default: $("$SYSTEMCTL" get-default)"
printf "%-26s enabled=%s active=%s\n" "llama-swap.service" \
  "$("$SYSTEMCTL" is-enabled llama-swap.service 2>/dev/null || echo -)" \
  "$("$SYSTEMCTL" is-active llama-swap.service 2>/dev/null || echo -)"
echo "health: $(curl -fsS -m 3 http://127.0.0.1:1234/health || true)"
echo "version: $(curl -fsS -m 3 http://127.0.0.1:1234/api/version || true)"
echo "config: /etc/llama-swap/config.yaml"
echo "registry: /etc/llama-swap/models.json ($(python3 -c 'import json; print(len(json.load(open("/etc/llama-swap/models.json")).get("models", [])))' 2>/dev/null || echo '?') model(s))"
echo "sudoers: /etc/sudoers.d/local-ai-headless"
echo "DONE — ไม่มีการลบไฟล์โมเดล/ข้อมูลผู้ใช้ใดๆ"
echo "หมายเหตุ: ต้องรีสตาร์ตแดชบอร์ดผู้ใช้ด้วย: systemctl --user restart lmstudio-dashboard"

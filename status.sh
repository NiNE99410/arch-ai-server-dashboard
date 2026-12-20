#!/usr/bin/env bash
# Show the state of the headless local-AI stack.
set -u

# Dashboard requires the single admin password from dashboard/.env.
DASH_URL="http://127.0.0.1:3001"
COOKIE_JAR="$(mktemp)"
trap 'rm -f "$COOKIE_JAR"' EXIT
# Password moved to state/admin.json (PBKDF2) in v2 — allow an explicit env var
# for this helper without writing the secret to disk.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="${DASHBOARD_ENV_FILE:-}"
if [ -z "$ENV_FILE" ] && [ -f "$SCRIPT_DIR/dashboard/.env" ]; then
  ENV_FILE="$SCRIPT_DIR/dashboard/.env"
fi
if [ -z "$ENV_FILE" ] && [ -r /etc/llama-swap/install-path ]; then
  INSTALL_PATH="$(head -n 1 /etc/llama-swap/install-path | tr -d '\r')"
  if [ -n "$INSTALL_PATH" ] && [ -f "$INSTALL_PATH/dashboard/.env" ]; then
    ENV_FILE="$INSTALL_PATH/dashboard/.env"
  fi
fi
DASH_PASS="${DASHBOARD_PASSWORD:-$(sed -n 's/^[[:space:]]*DASHBOARD_PASSWORD[[:space:]]*=[[:space:]]*//p' "${ENV_FILE:-/dev/null}" 2>/dev/null | tail -1 | sed -e 's/^"//' -e 's/"$//')}"
if [ -z "$DASH_PASS" ]; then
  echo "note: DASHBOARD_PASSWORD unset (admin password now lives in state/admin.json);"
  echo "      authenticated dashboard checks will be skipped. Run as:"
  echo "      DASHBOARD_PASSWORD='...' $0   (only works without 2FA)"
fi
if [ -n "$DASH_PASS" ]; then
  LOGIN_JSON="$(python3 -c 'import json,sys; print(json.dumps({"password": sys.argv[1], "remember": False}))' "$DASH_PASS" 2>/dev/null)"
  curl -s -o /dev/null --max-time 5 -c "$COOKIE_JAR" -H 'Content-Type: application/json' \
    -d "$LOGIN_JSON" "$DASH_URL/api/login" 2>/dev/null || true
fi

echo "===== boot target ====="
systemctl get-default

echo
echo "===== user services ====="
systemctl --user --no-pager --full status arch-ai-dashboard.service comfyui.service 2>&1 | sed -n '1,80p'

echo
echo "===== system llama-swap.service ====="
systemctl --no-pager --full status llama-swap.service 2>&1 | sed -n '1,28p' || true

echo
echo "===== listening ports ====="
ss -tlnp 2>/dev/null | grep -E ':22 |:1234 |:3000 |:3001 |:8188 |:11434 ' || true

echo
echo "===== llama-swap ====="
systemctl is-enabled llama-swap.service 2>/dev/null | sed 's/^/system service enabled: /' || true
systemctl is-active llama-swap.service 2>/dev/null | sed 's/^/system service active : /' || true
printf 'health: '
curl -s --max-time 3 http://127.0.0.1:1234/health 2>/dev/null || true
echo
curl -s --max-time 3 http://127.0.0.1:1234/api/version 2>/dev/null | python3 -c '
import sys, json
try:
    d = json.load(sys.stdin)
except Exception:
    print("version: no response"); raise SystemExit
print("version:", d.get("version"), "| commit", d.get("commit"), "| build", d.get("build_date"))
' 2>&1 || true
curl -s --max-time 5 http://127.0.0.1:1234/running 2>/dev/null | python3 -c '
import sys, json
try:
    d = json.load(sys.stdin)
except Exception:
    print("running: no response"); raise SystemExit
items = d.get("running") or []
print("loaded :", len(items))
for it in items:
    if isinstance(it, dict):
        print("  -", it.get("model") or it.get("id"), "| state", it.get("state"), "| ttl", it.get("ttl"))
' 2>&1 || true
curl -s --max-time 5 http://127.0.0.1:1234/v1/models 2>/dev/null | python3 -c '
import sys, json
try:
    d = json.load(sys.stdin)
except Exception:
    raise SystemExit
print("models :", len(d.get("data") or []), "in llama-swap /v1/models")
' 2>&1 || true

echo
echo "===== Dashboard ====="
curl -s -b "$COOKIE_JAR" -o /dev/null -w 'dashboard HTTP %{http_code}\n' --max-time 5 http://127.0.0.1:3001/ 2>&1 || true
curl -s -b "$COOKIE_JAR" --max-time 8 http://127.0.0.1:3001/api/status 2>/dev/null | python3 -c '
import sys, json
try:
    d = json.load(sys.stdin)
except Exception:
    print("dashboard api: no response"); raise SystemExit
lswap = d.get("llama_swap", {})
ver = (lswap.get("version") or {}).get("version") or "?"
print("llama-swap:", "up" if lswap.get("ok") else "down",
      "|", ver, "| models", lswap.get("models"), "| loaded", len(lswap.get("loaded") or []))
print("config  :", (d.get("config") or {}).get("config_path"))
print("ollama  :", "up" if d.get("ollama", {}).get("ok") else "down",
      "| models", d.get("ollama", {}).get("models"))
g = (d.get("gpu") or [{}])[0]
if g:
    print("gpu     :", g.get("name"), "| util", g.get("util"), "% | vram",
          g.get("mem_used"), "/", g.get("mem_total"), "MiB")
' 2>&1 || true
curl -s -b "$COOKIE_JAR" --max-time 8 http://127.0.0.1:3001/api/keys 2>/dev/null | python3 -c '
import sys, json
try:
    d = json.load(sys.stdin)
except Exception:
    raise SystemExit
print("api gw  :", "enabled" if d.get("api_enabled") else "disabled",
      "| key", "required" if d.get("require_key") else "optional",
      "| keys", len(d.get("keys", [])))
' 2>&1 || true
curl -s -b "$COOKIE_JAR" --max-time 8 "http://127.0.0.1:3001/api/usage?range=today" 2>/dev/null | python3 -c '
import sys, json
try:
    d = json.load(sys.stdin)
except Exception:
    raise SystemExit
t = d.get("totals", {})
print("usage   :", t.get("requests"), "req |",
      t.get("input_tokens"), "in /", t.get("output_tokens"), "out |",
      "avg", (t.get("avg_tps") if t.get("avg_tps") is not None else "—"), "tok/s")
' 2>&1 || true

echo
echo "===== Docker / Open WebUI ====="
docker ps --filter name=open-webui --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}' 2>&1 || true
curl -s --max-time 5 http://127.0.0.1:3000/api/version 2>/dev/null | python3 -c 'import sys,json; print("Open WebUI version:", json.load(sys.stdin).get("version"))' 2>/dev/null || true

echo
echo "===== ComfyUI (image generation) ====="
curl -s --max-time 5 http://127.0.0.1:8188/system_stats 2>/dev/null | python3 -c '
import sys, json
try:
    d = json.load(sys.stdin)
    s = d.get("system", {})
    print("comfyui : up | version", s.get("comfyui_version"), "| ram_free", s.get("ram_free"))
except Exception:
    print("comfyui : down")
' 2>&1 || true
curl -s -b "$COOKIE_JAR" --max-time 8 http://127.0.0.1:3001/api/images/models 2>/dev/null | python3 -c '
import sys, json
try:
    d = json.load(sys.stdin)
except Exception:
    raise SystemExit
models = d.get("models") or []
print("image models:", len(models))
for m in models:
    print("  -", m.get("id"))
' 2>&1 || true
curl -s -b "$COOKIE_JAR" --max-time 5 http://127.0.0.1:3001/api/images 2>/dev/null | python3 -c '
import sys, json
try:
    d = json.load(sys.stdin)
except Exception:
    raise SystemExit
n = sum(len(it.get("files") or []) for it in d.get("items") or [])
print("generated images:", n)
' 2>&1 || true

echo
echo "===== Open WebUI -> Ollama from inside container ====="
docker exec open-webui sh -lc 'curl -s -o /dev/null -w "ollama HTTP %{http_code}\n" --max-time 5 http://host.docker.internal:11434/api/tags' 2>&1 || true
docker exec open-webui sh -lc 'curl -s -o /dev/null -w "llama-swap HTTP %{http_code}\n" --max-time 5 http://host.docker.internal:1234/v1/models' 2>&1 || true
docker exec open-webui sh -lc 'curl -s -o /dev/null -w "comfyui  HTTP %{http_code}\n" --max-time 5 http://host.docker.internal:8188/system_stats' 2>&1 || true

echo
echo "===== RGB (OpenRGB) ====="
timeout 20 openrgb --list-devices 2>&1 | head -10 || true
systemctl --user is-enabled rgb-off.service 2>&1 || true
tailscale status 2>&1 | head -5 || true
tailscale ip -4 2>&1 || true

echo
echo "===== SSH ====="
systemctl is-enabled sshd 2>&1 || true
systemctl is-active sshd 2>&1 || true

echo
echo "===== GPU ====="
nvidia-smi --query-gpu=name,memory.used,memory.total,utilization.gpu --format=csv,noheader 2>&1 || true

echo
echo "===== URLs ====="
LAN_IP="$(ip -4 -o addr show scope global | awk '{print $4}' | cut -d/ -f1 | grep -v '^172\.17\.' | head -n1)"
TS_IP="$(tailscale ip -4 2>/dev/null | head -n1)"
printf 'Open WebUI  LAN      : http://%s:3000\n' "$LAN_IP"
printf 'Open WebUI  Tailscale: http://%s:3000\n' "$TS_IP"
printf 'Dashboard   LAN      : http://%s:3001\n' "$LAN_IP"
printf 'Dashboard   Tailscale: http://%s:3001\n' "$TS_IP"

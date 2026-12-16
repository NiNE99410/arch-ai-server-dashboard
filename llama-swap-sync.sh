#!/usr/bin/env bash
# Rescan GGUF models and atomically refresh the llama-swap config + registry.
# Installed as /usr/local/bin/llama-swap-sync (root mode, sudoers-limited) and
# also runnable as the normal user against the staging config during testing.
# Never deletes model/OS/data files — only writes the generated config files.
set -euo pipefail

TARGET_USER="${LLAMA_SWAP_USER:-${SUDO_USER:-$(id -un)}}"
TARGET_HOME="${LLAMA_SWAP_TARGET_HOME:-$(getent passwd "$TARGET_USER" | cut -d: -f6 2>/dev/null || echo "$HOME")}"
BASE="${LLAMA_SWAP_BASE_DIR:-$TARGET_HOME/local-ai-headless}"
MODELS_ROOT="${LLAMA_SWAP_MODELS_ROOT:-$TARGET_HOME/.lmstudio/models}"
RUNTIME="${LLAMA_SWAP_RUNTIME:-$BASE/llama.cpp/llama-server}"
OVERRIDES_DIR="${LLAMA_SWAP_OVERRIDES_DIR:-$BASE/dashboard/state/model-configs}"

if [ "$(id -u)" -eq 0 ]; then
  BIN="/usr/local/bin/llama-swap"
  SCAN="/usr/local/bin/llama-swap-scan"
  CFG="${LLAMA_SWAP_CONFIG:-/etc/llama-swap/config.yaml}"
  REG="${LLAMA_SWAP_REGISTRY:-/etc/llama-swap/models.json}"
else
  BIN="$BASE/bin/llama-swap"
  SCAN="$BASE/llama-swap-scan.py"
  CFG="${LLAMA_SWAP_CONFIG:-$BASE/llama-swap-config.yaml}"
  REG="${LLAMA_SWAP_REGISTRY:-$BASE/llama-swap-models.json}"
fi

[ -x "$BIN" ] || { echo "llama-swap binary not found/executable: $BIN" >&2; exit 1; }
[ -x "$SCAN" ] || { echo "llama-swap scanner not found/executable: $SCAN" >&2; exit 1; }
[ -x "$RUNTIME" ] || { echo "llama-server runtime not found/executable: $RUNTIME" >&2; exit 1; }
[ -d "$MODELS_ROOT" ] || { echo "models root not found: $MODELS_ROOT" >&2; exit 1; }

CFG_DIR="$(dirname "$CFG")"
mkdir -p "$CFG_DIR"
TMP="$CFG_DIR/.scan.$$"
cleanup() { rm -rf "$TMP"; }
trap cleanup EXIT
mkdir -p "$TMP"

"$SCAN" \
  --models-root "$MODELS_ROOT" \
  --runtime "$RUNTIME" \
  --overrides-dir "$OVERRIDES_DIR" \
  --config "$TMP/config.yaml" \
  --registry "$TMP/models.json" >/dev/null

"$BIN" -config "$TMP/config.yaml" -validate >/dev/null

if [ -f "$CFG" ]; then
  cp -p "$CFG" "$CFG.bak" 2>/dev/null || true
fi
install -m 644 "$TMP/config.yaml" "$CFG"
install -m 644 "$TMP/models.json" "$REG"

if [ "$(id -u)" -eq 0 ]; then
  # Match the sudoers entry exactly: /usr/bin/systemctl restart llama-swap.service
  if systemctl is-active --quiet llama-swap.service; then
    /usr/bin/systemctl restart llama-swap.service
  fi
fi

COUNT="$(python3 - "$REG" <<'PY' 2>/dev/null || echo '?'
import json, sys
try:
    with open(sys.argv[1], "r", encoding="utf-8") as f:
        print(len(json.load(f).get("models") or []))
except Exception:
    print("?")
PY
)"
echo "llama-swap config refreshed: ${COUNT} model(s)"

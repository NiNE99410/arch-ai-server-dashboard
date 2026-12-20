#!/usr/bin/env bash
# Rescan GGUF models and atomically refresh the llama-swap config + registry.
# Installed as /usr/local/bin/llama-swap-sync (root mode, sudoers-limited) and
# also runnable as the normal user against the staging config during testing.
# Never deletes model/OS/data files — only writes the generated config files.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

TARGET_USER="${LLAMA_SWAP_USER:-${SUDO_USER:-$(id -un)}}"
TARGET_HOME="${LLAMA_SWAP_TARGET_HOME:-$(getent passwd "$TARGET_USER" | cut -d: -f6 2>/dev/null || echo "$HOME")}"
if [ -z "$TARGET_HOME" ]; then TARGET_HOME="$HOME"; fi

expand_home_path() {
  local p="$1"
  case "$p" in
    "~") printf '%s\n' "$TARGET_HOME" ;;
    "~/"*) printf '%s\n' "$TARGET_HOME/${p#\~/}" ;;
    *) printf '%s\n' "$p" ;;
  esac
}

# Resolve the repository/install root without assuming a fixed directory name.
#  - explicit env LLAMA_SWAP_BASE_DIR
#  - repo checkout: this script sits next to llama-swap-scan.py + dashboard/
#  - installed copy (/usr/local/bin): /etc/llama-swap/install-path record
#  - fallback: auto-detect a repo checkout under the target user's home
resolve_base() {
  local cand=""
  if [ -n "${LLAMA_SWAP_BASE_DIR:-}" ]; then
    expand_home_path "$LLAMA_SWAP_BASE_DIR"
    return 0
  fi
  if [ -f "$SCRIPT_DIR/llama-swap-scan.py" ] && [ -f "$SCRIPT_DIR/dashboard/server.py" ]; then
    printf '%s\n' "$SCRIPT_DIR"
    return 0
  fi
  if [ -r /etc/llama-swap/install-path ] && [ -s /etc/llama-swap/install-path ]; then
    cand="$(head -n 1 /etc/llama-swap/install-path | tr -d '\r')"
    cand="$(expand_home_path "$cand")"
    if [ -n "$cand" ] && [ -f "$cand/dashboard/server.py" ] && [ -f "$cand/llama-swap-scan.py" ]; then
      printf '%s\n' "${cand%/}"
      return 0
    fi
  fi
  for cand in "$TARGET_HOME"/*; do
    if [ -f "$cand/dashboard/server.py" ] && [ -f "$cand/llama-swap-scan.py" ]; then
      printf '%s\n' "${cand%/}"
      return 0
    fi
  done
  return 1
}

if ! BASE="$(resolve_base)"; then
  echo "cannot locate install directory (set LLAMA_SWAP_BASE_DIR)" >&2
  exit 1
fi
BASE="${BASE%/}"

env_value_from_dashboard_env() {
  local key="$1"
  local env_file="$BASE/dashboard/.env"
  [ -r "$env_file" ] || return 0
  sed -n "s/^[[:space:]]*${key}[[:space:]]*=[[:space:]]*//p" "$env_file" \
    | tail -1 | tr -d '\r' \
    | sed -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'$//"
}

# Models root precedence: explicit env > dashboard/.env > root-installer record > default.
ENV_MODELS_ROOT="$(env_value_from_dashboard_env MODELS_ROOT | head -1)"
FILE_MODELS_ROOT=""
if [ -r /etc/llama-swap/models-root ] && [ -s /etc/llama-swap/models-root ]; then
  FILE_MODELS_ROOT="$(head -n 1 /etc/llama-swap/models-root | tr -d '\r')"
fi
MODELS_ROOT="${LLAMA_SWAP_MODELS_ROOT:-${MODELS_ROOT:-${ENV_MODELS_ROOT:-${FILE_MODELS_ROOT:-$TARGET_HOME/.lmstudio/models}}}}"
MODELS_ROOT="$(expand_home_path "$MODELS_ROOT")"
MODELS_ROOT="${MODELS_ROOT%/}"

# llama.cpp installs libllama*.so / libggml*.so in e.g. /usr/local/lib, which
# is not on the default Arch loader path. Export it so every llama-server we
# validate (and anything spawned from here) can find libllama-server-impl.so.
detect_llama_lib_dir() {
  local saved="" saved_runtime="" d
  if [ -r /etc/llama-swap/lib-path ]; then
    saved="$(head -n 1 /etc/llama-swap/lib-path | tr -d '\r')"
  fi
  if [ -r /etc/llama-swap/runtime ]; then
    saved_runtime="$(head -n 1 /etc/llama-swap/runtime | tr -d '\r')"
  fi
  for d in \
    "${LLAMA_SWAP_LIB_DIR:-}" \
    "${LLAMA_CPP_LIB_DIR:-}" \
    "$saved" \
    /usr/local/lib \
    /usr/local/lib64 \
    /usr/lib \
    /usr/lib64 \
    "$BASE/llama.cpp/build/bin" \
    "$BASE/llama.cpp/build/src" \
    "$BASE/llama.cpp/build/lib" \
    "$(dirname "${LLAMA_SWAP_RUNTIME:-$BASE/llama.cpp/llama-server}" 2>/dev/null || true)" \
    "$(dirname "${saved_runtime:-$BASE/llama.cpp/llama-server}" 2>/dev/null || true)"; do
    [ -n "$d" ] || continue
    if compgen -G "$d/libllama-server-impl.so*" >/dev/null 2>&1 || \
       compgen -G "$d/libllama.so*" >/dev/null 2>&1 || \
       compgen -G "$d/libggml*.so*" >/dev/null 2>&1; then
      printf '%s\n' "$d"
      return 0
    fi
  done
  # Fallback for non-standard build layouts.
  local found
  found="$(find "$BASE/llama.cpp/build" /usr/local/lib /usr/local/lib64 /usr/lib /usr/lib64 \
    -maxdepth 5 \( -name 'libllama-server-impl.so*' -o -name 'libllama.so*' -o -name 'libggml*.so*' \) \
    -print -quit 2>/dev/null || true)"
  if [ -n "$found" ]; then
    dirname "$found"
    return 0
  fi
  return 1
}

LLAMA_LIB_DIR="$(detect_llama_lib_dir || true)"
LLAMA_LD_PATH="/opt/cuda/lib64:/opt/rocm/lib"
if [ -n "$LLAMA_LIB_DIR" ]; then
  LLAMA_LD_PATH="$LLAMA_LIB_DIR:$LLAMA_LD_PATH"
fi
export LD_LIBRARY_PATH="$LLAMA_LD_PATH${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"

runtime_works() {
  local rt="$1"
  [ -x "$rt" ] || return 1
  "$rt" --version >/dev/null 2>&1
}

ENV_RUNTIME="$(env_value_from_dashboard_env LLAMA_SWAP_RUNTIME | head -1)"
RUNTIME_CANDIDATES=()
[ -n "${LLAMA_SWAP_RUNTIME:-}" ] && RUNTIME_CANDIDATES+=("$LLAMA_SWAP_RUNTIME")
[ -n "$ENV_RUNTIME" ] && RUNTIME_CANDIDATES+=("$ENV_RUNTIME")
RUNTIME_CANDIDATES+=("$BASE/llama.cpp/llama-server")
if [ -r /etc/llama-swap/runtime ] && [ -s /etc/llama-swap/runtime ]; then
  RUNTIME_CANDIDATES+=("$(head -n 1 /etc/llama-swap/runtime | tr -d '\r')")
fi
RUNTIME_CANDIDATES+=("/usr/local/bin/llama-server")
if command -v llama-server >/dev/null 2>&1; then
  RUNTIME_CANDIDATES+=("$(command -v llama-server)")
fi

RUNTIME=""
for cand in "${RUNTIME_CANDIDATES[@]}"; do
  cand="$(expand_home_path "$cand")"
  [ -n "$cand" ] || continue
  if runtime_works "$cand"; then
    RUNTIME="$cand"
    break
  fi
done
if [ -z "$RUNTIME" ]; then
  echo "llama-server runtime ที่รัน --version ผ่านไม่พบ (อาจหา libllama-server-impl.so ไม่เจอ)" >&2
  echo "  lib dir : ${LLAMA_LIB_DIR:-<not found>}" >&2
  echo "  tried   : ${RUNTIME_CANDIDATES[*]}" >&2
  FIRST_CAND="${RUNTIME_CANDIDATES[0]:-}"
  if [ -n "$FIRST_CAND" ] && [ -x "$FIRST_CAND" ]; then
    echo "  error   : $("$FIRST_CAND" --version 2>&1 | head -n 2 || true)" >&2
  fi
  echo "  แก้ไข: sudo ./install.sh --stages=03 (build/install llama.cpp ใหม่) หรือตั้ง LLAMA_SWAP_LIB_DIR=<dir ที่มี libllama*.so>" >&2
  exit 1
fi

# Persist the working runtime + lib dir for the system service (root mode).
if [ "$(id -u)" -eq 0 ] && [ -d /etc/llama-swap ]; then
  printf '%s\n' "$RUNTIME" > /etc/llama-swap/runtime
  chmod 644 /etc/llama-swap/runtime
  if [ -n "$LLAMA_LIB_DIR" ]; then
    printf '%s\n' "$LLAMA_LIB_DIR" > /etc/llama-swap/lib-path
    chmod 644 /etc/llama-swap/lib-path
    install -d -m 755 /etc/ld.so.conf.d
    printf '%s\n' "$LLAMA_LIB_DIR" > /etc/ld.so.conf.d/arch-ai-llama.conf
    chmod 644 /etc/ld.so.conf.d/arch-ai-llama.conf
    # Migrate the filename written by earlier installer versions.
    rm -f /etc/ld.so.conf.d/llama-cpp.conf
    ldconfig 2>/dev/null || true
  fi
fi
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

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
#   5. Installs /etc/sudoers.d/arch-ai-dashboard with NOPASSWD ONLY for:
#        /usr/bin/systemctl reboot|poweroff|restart|start|stop llama-swap.service
#        /usr/local/bin/llama-swap-sync
#        /usr/bin/openrgb
#   6. Enables + starts the llama-swap system service on port 1234.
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
TARGET_GROUP="$(id -gn "$TARGET_USER")"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Resolve the repo/install root dynamically (never assume a fixed folder name).
if [ -n "${LLAMA_SWAP_BASE_DIR:-}" ]; then
  BASE="$LLAMA_SWAP_BASE_DIR"
elif [ -f "$SCRIPT_DIR/llama-swap-scan.py" ]; then
  BASE="$SCRIPT_DIR"
elif [ -r /etc/llama-swap/install-path ] && [ -s /etc/llama-swap/install-path ]; then
  BASE="$(head -n 1 /etc/llama-swap/install-path | tr -d '\r')"
else
  BASE="$SCRIPT_DIR"
fi
BASE="${BASE%/}"

# Models root: explicit env > dashboard/.env (MODELS_DIR, then legacy MODELS_ROOT) > previous record > default.
EXPLICIT_MODELS_ROOT="${LLAMA_SWAP_MODELS_DIR:-${LLAMA_SWAP_MODELS_ROOT:-${MODELS_DIR:-${MODELS_ROOT:-}}}}"
if [ -n "$EXPLICIT_MODELS_ROOT" ]; then
  MODELS_ROOT="$EXPLICIT_MODELS_ROOT"
else
  ENV_MODELS_DIR=""
  ENV_MODELS_ROOT=""
  if [ -r "$BASE/dashboard/.env" ]; then
    ENV_MODELS_DIR="$(sed -n 's/^[[:space:]]*MODELS_DIR[[:space:]]*=[[:space:]]*//p' "$BASE/dashboard/.env" \
      | tail -1 | tr -d '\r' \
      | sed -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'$//")"
    if [ -z "$ENV_MODELS_DIR" ]; then
      ENV_MODELS_ROOT="$(sed -n 's/^[[:space:]]*MODELS_ROOT[[:space:]]*=[[:space:]]*//p' "$BASE/dashboard/.env" \
        | tail -1 | tr -d '\r' \
        | sed -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'$//")"
    fi
  fi
  FILE_MODELS_ROOT=""
  if [ -r /etc/llama-swap/models-root ] && [ -s /etc/llama-swap/models-root ]; then
    FILE_MODELS_ROOT="$(head -n 1 /etc/llama-swap/models-root | tr -d '\r')"
  fi
  MODELS_ROOT="${ENV_MODELS_DIR:-${ENV_MODELS_ROOT:-${FILE_MODELS_ROOT:-$TARGET_HOME/.local/share/arch-local-ai/models}}}"
fi
case "$MODELS_ROOT" in
  "~") MODELS_ROOT="$TARGET_HOME" ;;
  "~/"*) MODELS_ROOT="$TARGET_HOME/${MODELS_ROOT#\~/}" ;;
esac
MODELS_ROOT="${MODELS_ROOT%/}"

# llama.cpp installs shared libraries (libllama-server-impl.so, libllama.so,
# libggml*.so) into /usr/local/lib, which is NOT on the default Arch loader
# path. Without registering it or exporting LD_LIBRARY_PATH, llama-server dies:
#   error while loading shared libraries: libllama-server-impl.so: cannot open
#   shared object file: No such file or directory
llama_lib_candidates() {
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
    "$(dirname "$BASE/llama.cpp/llama-server" 2>/dev/null || true)" \
    "$(dirname "${saved_runtime:-$BASE/llama.cpp/llama-server}" 2>/dev/null || true)"; do
    [ -n "$d" ] || continue
    if compgen -G "$d/libllama-server-impl.so*" >/dev/null 2>&1 || \
       compgen -G "$d/libllama.so*" >/dev/null 2>&1 || \
       compgen -G "$d/libggml*.so*" >/dev/null 2>&1; then
      printf '%s\n' "$d"
    fi
  done
  # Fallback for non-standard build layouts.
  local found
  found="$(find "$BASE/llama.cpp/build" /usr/local/lib /usr/local/lib64 /usr/lib /usr/lib64 \
    -maxdepth 5 \( -name 'libllama-server-impl.so*' -o -name 'libllama.so*' -o -name 'libggml*.so*' \) \
    -print -quit 2>/dev/null || true)"
  if [ -n "$found" ]; then
    dirname "$found"
  fi
}

detect_llama_lib_dir() {
  local d
  d="$(llama_lib_candidates | head -n 1 || true)"
  [ -n "$d" ] || return 1
  printf '%s\n' "$d"
}

register_llama_lib_path() {
  local libdir="$1"
  [ -n "$libdir" ] || return 0
  install -d -m 755 /etc/ld.so.conf.d
  printf '%s\n' "$libdir" > /etc/ld.so.conf.d/arch-ai-llama.conf
  chmod 644 /etc/ld.so.conf.d/arch-ai-llama.conf
  # Migrate the filename written by earlier installer versions.
  rm -f /etc/ld.so.conf.d/llama-cpp.conf
  ldconfig 2>/dev/null || true
}

llama_runtime_works() {
  local rt="$1" ld_path="$2"
  [ -x "$rt" ] || return 1
  LD_LIBRARY_PATH="${ld_path}${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" \
    "$rt" --version >/dev/null 2>&1
}

# Strata ships as a per-user CLI + engine/components under ~/.local/share/strata.
# Some builds bundle shared libraries that must be visible to the llama-swap
# service that runs prepared .strata models.
find_strata_bin() {
  local saved="" cand env_bin=""
  if [ -r "$BASE/dashboard/.env" ]; then
    env_bin="$(sed -n 's/^[[:space:]]*STRATA_BIN[[:space:]]*=[[:space:]]*//p' "$BASE/dashboard/.env" \
      | tail -1 | tr -d '\r' \
      | sed -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'$//")"
  fi
  if [ -r /etc/llama-swap/strata-bin ]; then
    saved="$(head -n 1 /etc/llama-swap/strata-bin | tr -d '\r')"
  fi
  for cand in \
    "${STRATA_BIN:-}" \
    "$env_bin" \
    "$saved" \
    "$TARGET_HOME/.local/bin/strata" \
    "$(command -v strata 2>/dev/null || true)"; do
    case "$cand" in
      "~") cand="$TARGET_HOME" ;;
      "~/"*) cand="$TARGET_HOME/${cand#\~/}" ;;
    esac
    [ -n "$cand" ] || continue
    if [ -x "$cand" ]; then
      printf '%s\n' "$cand"
      return 0
    fi
  done
  return 1
}

dir_has_strata_libs() {
  local d="$1"
  [ -n "$d" ] && [ -d "$d" ] || return 1
  compgen -G "$d/libstrata*.so*" >/dev/null 2>&1 && return 0
  compgen -G "$d/libggml*.so*" >/dev/null 2>&1 && return 0
  compgen -G "$d/*.so*" >/dev/null 2>&1 && return 0
  return 1
}

detect_strata_lib_dir() {
  local bin="${1:-}" saved="" d root found realbin=""
  if [ -r /etc/llama-swap/strata-lib-path ]; then
    saved="$(head -n 1 /etc/llama-swap/strata-lib-path | tr -d '\r')"
  fi
  if [ -n "$bin" ]; then
    realbin="$(readlink -f "$bin" 2>/dev/null || printf '%s' "$bin")"
  fi
  root="$TARGET_HOME/.local/share/strata"
  for d in \
    "${STRATA_LIB_DIR:-}" \
    "$saved" \
    "$root/lib" \
    "$root/engine/lib" \
    "$root/run/lib" \
    $(if [ -n "$realbin" ]; then dirname "$realbin"; fi) \
    "$TARGET_HOME/.local/lib" \
    "$TARGET_HOME/Strata-data/lib"; do
    if dir_has_strata_libs "$d"; then
      (cd "$d" && pwd)
      return 0
    fi
  done
  for root in "$TARGET_HOME/.local/share/strata" "$TARGET_HOME/Strata-data" "$(dirname "${realbin:-/nonexistent}")"; do
    [ -d "$root" ] || continue
    found="$(find "$root" -maxdepth 6 -type f \( -name 'libstrata*.so*' -o -name 'lib*.so*' \) -print -quit 2>/dev/null || true)"
    if [ -n "$found" ]; then
      dirname "$found"
      return 0
    fi
  done
  return 1
}

register_strata_lib_path() {
  local libdir="$1"
  [ -n "$libdir" ] || return 0
  install -d -m 755 /etc/ld.so.conf.d
  printf '%s\n' "$libdir" > /etc/ld.so.conf.d/arch-ai-strata.conf
  chmod 644 /etc/ld.so.conf.d/arch-ai-strata.conf
  ldconfig 2>/dev/null || true
}

RUNTIME_CANDIDATES=()
[ -n "${LLAMA_SWAP_RUNTIME:-}" ] && RUNTIME_CANDIDATES+=("$LLAMA_SWAP_RUNTIME")
RUNTIME_CANDIDATES+=("$BASE/llama.cpp/llama-server")
if [ -r /etc/llama-swap/runtime ] && [ -s /etc/llama-swap/runtime ]; then
  RUNTIME_CANDIDATES+=("$(head -n 1 /etc/llama-swap/runtime | tr -d '\r')")
fi
RUNTIME_CANDIDATES+=("/usr/local/bin/llama-server")
if command -v llama-server >/dev/null 2>&1; then
  RUNTIME_CANDIDATES+=("$(command -v llama-server)")
fi
RUNTIME="${RUNTIME_CANDIDATES[0]:-$BASE/llama.cpp/llama-server}"
SYSTEMCTL="${SYSTEMCTL:-/usr/bin/systemctl}"

LLAMA_SWAP_SRC=""
if [ -x "$BASE/bin/llama-swap" ]; then
  LLAMA_SWAP_SRC="$BASE/bin/llama-swap"
elif [ -x /usr/local/bin/llama-swap ]; then
  LLAMA_SWAP_SRC="/usr/local/bin/llama-swap"
elif command -v llama-swap >/dev/null 2>&1; then
  LLAMA_SWAP_SRC="$(command -v llama-swap)"
else
  echo "ไม่พบ $BASE/bin/llama-swap หรือ llama-swap ในระบบ" >&2
  exit 1
fi
[ -x "$BASE/llama-swap-scan.py" ] || { echo "ไม่พบ $BASE/llama-swap-scan.py" >&2; exit 1; }
[ -f "$BASE/llama-swap-sync.sh" ] || { echo "ไม่พบ $BASE/llama-swap-sync.sh" >&2; exit 1; }
install -d -o "$TARGET_USER" -g "$TARGET_GROUP" -m 755 "$MODELS_ROOT"
[ -d "$MODELS_ROOT" ] || { echo "ไม่พบโฟลเดอร์โมเดล: $MODELS_ROOT" >&2; exit 1; }
[ -x "$SYSTEMCTL" ] || { echo "ไม่พบ systemctl: $SYSTEMCTL" >&2; exit 1; }
install -d -o "$TARGET_USER" -g "$TARGET_GROUP" -m 755 /etc/llama-swap

LLAMA_LIB_DIR="$(detect_llama_lib_dir || true)"
STRATA_BIN="$(find_strata_bin || true)"
STRATA_LIB_DIR="$(detect_strata_lib_dir "$STRATA_BIN" || true)"
LLAMA_LD_PATH="/opt/cuda/lib64:/opt/rocm/lib"
if [ -n "$STRATA_LIB_DIR" ]; then
  LLAMA_LD_PATH="$STRATA_LIB_DIR:$LLAMA_LD_PATH"
  register_strata_lib_path "$STRATA_LIB_DIR"
fi
if [ -n "$LLAMA_LIB_DIR" ]; then
  LLAMA_LD_PATH="$LLAMA_LIB_DIR:$LLAMA_LD_PATH"
  # Register the library directory system-wide as well, so llama-server (and
  # any tool run outside systemd) works without a manual LD_LIBRARY_PATH.
  register_llama_lib_path "$LLAMA_LIB_DIR"
fi

RUNTIME_OK=0
for cand in "${RUNTIME_CANDIDATES[@]}"; do
  [ -n "$cand" ] || continue
  if llama_runtime_works "$cand" "$LLAMA_LD_PATH"; then
    RUNTIME="$cand"
    RUNTIME_OK=1
    break
  fi
done
if [ "$RUNTIME_OK" -ne 1 ]; then
  RUNTIME_ERR="$(LD_LIBRARY_PATH="$LLAMA_LD_PATH" "$RUNTIME" --version 2>&1 | head -n 3 || true)"
  echo "llama-server รัน --version ไม่ผ่าน (libllama-server-impl.so / shared library?)" >&2
  echo "  runtime: $RUNTIME" >&2
  echo "  lib dir: ${LLAMA_LIB_DIR:-<not found>}" >&2
  echo "  error  : ${RUNTIME_ERR:-<none>}" >&2
  echo "  แก้ไข: build/install llama.cpp ใหม่ (sudo ./install.sh --stages=03) หรือตั้ง LLAMA_SWAP_LIB_DIR=<dir ที่มี libllama*.so>" >&2
  exit 1
fi

echo "== 1) ติดตั้ง binary + scanner + sync helper =="
if [ "$LLAMA_SWAP_SRC" != "/usr/local/bin/llama-swap" ]; then
  install -m 755 -o root -g root "$LLAMA_SWAP_SRC" /usr/local/bin/llama-swap
fi
install -m 755 -o root -g root "$BASE/llama-swap-scan.py" /usr/local/bin/llama-swap-scan
install -m 755 -o root -g root "$BASE/llama-swap-sync.sh" /usr/local/bin/llama-swap-sync
# Persist the resolved paths so the installed sync helper works from any
# repo folder name and keeps seeing the same models root as the dashboard.
install -d -o "$TARGET_USER" -g "$TARGET_GROUP" -m 755 /etc/llama-swap
printf '%s\n' "$BASE" > /etc/llama-swap/install-path
printf '%s\n' "$MODELS_ROOT" > /etc/llama-swap/models-root
printf '%s\n' "$RUNTIME" > /etc/llama-swap/runtime
if [ -n "$LLAMA_LIB_DIR" ]; then
  printf '%s\n' "$LLAMA_LIB_DIR" > /etc/llama-swap/lib-path
  chmod 644 /etc/llama-swap/lib-path
else
  rm -f /etc/llama-swap/lib-path
fi
if [ -n "$STRATA_BIN" ]; then
  printf '%s\n' "$STRATA_BIN" > /etc/llama-swap/strata-bin
  chmod 644 /etc/llama-swap/strata-bin
else
  rm -f /etc/llama-swap/strata-bin
fi
if [ -n "$STRATA_LIB_DIR" ]; then
  printf '%s\n' "$STRATA_LIB_DIR" > /etc/llama-swap/strata-lib-path
  chmod 644 /etc/llama-swap/strata-lib-path
else
  rm -f /etc/llama-swap/strata-lib-path
fi
chmod 644 /etc/llama-swap/install-path /etc/llama-swap/models-root /etc/llama-swap/runtime
if [ -f "$BASE/scripts/uninstall_ai_stack.sh" ]; then
  install -m 755 -o root -g root "$BASE/scripts/uninstall_ai_stack.sh" /usr/local/bin/ai-stack-uninstall
fi
/usr/local/bin/llama-swap -version || true

echo "== 2) สร้าง config/registry จากไฟล์ GGUF (scan + validate) =="
LLAMA_SWAP_USER="$TARGET_USER" LLAMA_SWAP_TARGET_HOME="$TARGET_HOME" \
  LLAMA_SWAP_MODELS_DIR="$MODELS_ROOT" LLAMA_SWAP_MODELS_ROOT="$MODELS_ROOT" \
  LLAMA_SWAP_RUNTIME="$RUNTIME" \
  LLAMA_SWAP_LIB_DIR="$LLAMA_LIB_DIR" \
  STRATA_BIN="$STRATA_BIN" STRATA_LIB_DIR="$STRATA_LIB_DIR" \
  LLAMA_SWAP_CONFIG=/etc/llama-swap/config.yaml \
  LLAMA_SWAP_REGISTRY=/etc/llama-swap/models.json \
  /usr/local/bin/llama-swap-sync
/usr/local/bin/llama-swap -config /etc/llama-swap/config.yaml -validate

echo "== 3) เขียน systemd unit: llama-swap.service =="
cat > /etc/systemd/system/llama-swap.service <<EOF
[Unit]
Description=llama-swap OpenAI-compatible LLM router (llama.cpp CUDA)
After=network-online.target
Wants=network-online.target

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
Environment=LD_LIBRARY_PATH=$LLAMA_LD_PATH
Environment=PATH=/usr/local/bin:/usr/bin:/bin

[Install]
WantedBy=multi-user.target
EOF
chmod 644 /etc/systemd/system/llama-swap.service

echo "== 4) sudoers แบบจำกัดคำสั่ง ($TARGET_USER) =="
SUDOERS_FILE=/etc/sudoers.d/arch-ai-dashboard
sudoers_tmp="$(mktemp)"
cat > "$sudoers_tmp" <<EOF
# Arch AI Dashboard — limited root actions only (no general sudo)
$TARGET_USER ALL=(root) NOPASSWD: /usr/bin/systemctl reboot
$TARGET_USER ALL=(root) NOPASSWD: /usr/bin/systemctl poweroff
$TARGET_USER ALL=(root) NOPASSWD: /usr/bin/systemctl restart llama-swap.service
$TARGET_USER ALL=(root) NOPASSWD: /usr/bin/systemctl start llama-swap.service
$TARGET_USER ALL=(root) NOPASSWD: /usr/bin/systemctl stop llama-swap.service
$TARGET_USER ALL=(root) NOPASSWD: /usr/local/bin/llama-swap-sync
$TARGET_USER ALL=(root) NOPASSWD: /usr/local/bin/ai-stack-uninstall
$TARGET_USER ALL=(root) NOPASSWD: /usr/bin/nvidia-smi
$TARGET_USER ALL=(root) NOPASSWD: /usr/bin/cpupower
$TARGET_USER ALL=(root) NOPASSWD: /usr/bin/renice
$TARGET_USER ALL=(root) NOPASSWD: /usr/bin/openrgb
EOF
if [ -x /usr/bin/visudo ]; then
  /usr/bin/visudo -cf "$sudoers_tmp" >/dev/null
fi
install -d -m 755 /etc/sudoers.d
install -m 440 -o root -g root "$sudoers_tmp" "$SUDOERS_FILE"
rm -f "$sudoers_tmp"

echo "== 5) เปิดใช้งาน llama-swap.service =="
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

echo "== 6) ตรวจสอบผล =="
echo "default: $("$SYSTEMCTL" get-default)"
printf "%-26s enabled=%s active=%s\n" "llama-swap.service" \
  "$("$SYSTEMCTL" is-enabled llama-swap.service 2>/dev/null || echo -)" \
  "$("$SYSTEMCTL" is-active llama-swap.service 2>/dev/null || echo -)"
echo "health: $(curl -fsS -m 3 http://127.0.0.1:1234/health || true)"
echo "version: $(curl -fsS -m 3 http://127.0.0.1:1234/api/version || true)"
echo "config: /etc/llama-swap/config.yaml"
echo "registry: /etc/llama-swap/models.json ($(python3 -c 'import json; print(len(json.load(open("/etc/llama-swap/models.json")).get("models", [])))' 2>/dev/null || echo '?') model(s))"
echo "sudoers: $SUDOERS_FILE"
echo "DONE — ไม่มีการลบไฟล์โมเดล/ข้อมูลผู้ใช้ใดๆ"
echo "หมายเหตุ: ต้องรีสตาร์ตแดชบอร์ดผู้ใช้ด้วย: systemctl --user restart arch-ai-dashboard"

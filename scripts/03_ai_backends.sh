#!/usr/bin/env bash
# Stage 03 — AI backends: llama.cpp (CUDA/ROCm/CPU), llama-swap, Open WebUI.
set -euo pipefail
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"
require_pacman_unlocked
COMPONENTS_ONLY="${COMPONENTS_ONLY:-0}"
UNINSTALL_OLLAMA="${UNINSTALL_OLLAMA:-0}"
UNINSTALL_OPENWEBUI="${UNINSTALL_OPENWEBUI:-0}"
UNINSTALL_COMFYUI="${UNINSTALL_COMFYUI:-0}"
UNINSTALL_OPENRGB="${UNINSTALL_OPENRGB:-0}"
UNINSTALL_STRATA="${UNINSTALL_STRATA:-0}"
UNINSTALL_TAILSCALE="${UNINSTALL_TAILSCALE:-0}"
UNINSTALL_CLOUDFLARE="${UNINSTALL_CLOUDFLARE:-0}"
UNINSTALL_ANY=0
if [ "$UNINSTALL_OLLAMA" = "1" ] || [ "$UNINSTALL_OPENWEBUI" = "1" ] || \
   [ "$UNINSTALL_COMFYUI" = "1" ] || [ "$UNINSTALL_OPENRGB" = "1" ] || \
   [ "$UNINSTALL_STRATA" = "1" ] || [ "$UNINSTALL_TAILSCALE" = "1" ] || \
   [ "$UNINSTALL_CLOUDFLARE" = "1" ]; then
  UNINSTALL_ANY=1
fi
STRATA_ONLY_RUN=0
if [ "$COMPONENTS_ONLY" = "1" ] && \
   { [ "${INSTALL_STRATA:-0}" = "1" ] || [ "${STRATA_UPDATE:-0}" = "1" ] || [ "$UNINSTALL_STRATA" = "1" ]; } && \
   [ "${INSTALL_OLLAMA:-0}" != "1" ] && \
   [ "${INSTALL_OPENWEBUI:-0}" != "1" ] && \
   [ "${INSTALL_COMFYUI:-0}" != "1" ] && \
   [ "${INSTALL_OPENRGB:-0}" != "1" ] && \
   [ "${INSTALL_TAILSCALE:-0}" != "1" ] && \
   [ "${INSTALL_CLOUDFLARE:-0}" != "1" ] && \
   [ "${UPDATE_CLOUDFLARE:-0}" != "1" ] && \
   [ "$UNINSTALL_OLLAMA" != "1" ] && \
   [ "$UNINSTALL_OPENWEBUI" != "1" ] && \
   [ "$UNINSTALL_COMFYUI" != "1" ] && \
   [ "$UNINSTALL_OPENRGB" != "1" ] && \
   [ "$UNINSTALL_TAILSCALE" != "1" ] && \
   [ "$UNINSTALL_CLOUDFLARE" != "1" ]; then
  STRATA_ONLY_RUN=1
fi
if is_dry; then
  info "dry-run: root check skipped (nothing will be changed)"
elif [ "$STRATA_ONLY_RUN" = "1" ]; then
  if [ "$(id -u)" -ne 0 ]; then
    info "strata-only components run: using current user $(id -un) without root"
  fi
else
  require_root
fi

GPU_VENDOR="$(state_get GPU_VENDOR "$(detect_gpu_vendor)")"
AMD_BACKEND="$(state_get AMD_BACKEND "${AMD_BACKEND:-vulkan}")"
MODELS_ROOT="$(resolve_models_dir)"
DASHBOARD_STATE_DIR="$(resolve_dashboard_state)"
DASHBOARD_LOG_DIR_PATH="$(resolve_dashboard_log_dir)"
LLAMA_CPP_DIR="$INSTALL_DIR/llama.cpp"
LLAMA_SWAP_BIN="$INSTALL_DIR/bin/llama-swap"

if [ "$GPU_VENDOR" = "AMD" ]; then
  section "03 · ai backends (gpu=$GPU_VENDOR, amd=$AMD_BACKEND)"
else
  section "03 · ai backends (gpu=$GPU_VENDOR)"
fi

# --- models dir -----------------------------------------------------------
if [ "$UNINSTALL_ANY" != "1" ]; then
  ensure_target_dir "$MODELS_ROOT" 755
  ensure_target_dir "$DASHBOARD_STATE_DIR" 700
  ensure_target_dir "$DASHBOARD_STATE_DIR/model-configs" 700
  ensure_target_dir "$DASHBOARD_LOG_DIR_PATH" 750
fi
info "models root: $MODELS_ROOT"

# COMPONENTS_ONLY=1 is used by the dashboard's "optional components" installer:
# it reuses this stage for Open WebUI / ComfyUI / OpenRGB / Ollama / Strata
# without touching llama.cpp or the llama-swap service.
COMPONENTS_ONLY="${COMPONENTS_ONLY:-0}"
if [ "$COMPONENTS_ONLY" = "1" ]; then
  info "components-only mode: skipping llama.cpp / llama-swap bootstrap"
else

# --- llama.cpp ------------------------------------------------------------
ensure_llama_build_deps() {
  if is_dry; then
    info "[dry-run] would ensure llama.cpp build deps: cmake ninja base-devel git"
    return 0
  fi
  local -a missing=()
  local tool
  for tool in cmake ninja git make gcc g++; do
    have "$tool" || missing+=("$tool")
  done
  if [ "${#missing[@]}" -gt 0 ]; then
    log "installing llama.cpp build dependencies (missing: ${missing[*]})"
    pac_install cmake ninja base-devel git
  fi
  if ! have cmake; then
    die "cmake is required to build llama.cpp but was not found — install it with: sudo pacman -Syu --needed --noconfirm cmake base-devel git"
  fi
  if ! have make && ! have ninja; then
    die "no build tool found — install base-devel (make) or ninja before building llama.cpp"
  fi
}

# Detect where llama.cpp installed libllama-server-impl.so / libllama*.so /
# libggml*.so*, independent of the repo folder name or distro libdir.
detect_llama_lib_dir_local() {
  local d saved="" found
  if [ -r /etc/llama-swap/lib-path ]; then
    saved="$(head -n 1 /etc/llama-swap/lib-path | tr -d '\r')"
  fi
  for d in \
    "${LLAMA_SWAP_LIB_DIR:-}" \
    "${LLAMA_CPP_LIB_DIR:-}" \
    "$saved" \
    /usr/local/lib \
    /usr/local/lib64 \
    /usr/lib \
    /usr/lib64 \
    "$LLAMA_CPP_DIR/build/bin" \
    "$LLAMA_CPP_DIR/build/src" \
    "$LLAMA_CPP_DIR/build/lib"; do
    [ -n "$d" ] || continue
    if compgen -G "$d/libllama-server-impl.so*" >/dev/null 2>&1 || \
       compgen -G "$d/libllama.so*" >/dev/null 2>&1 || \
       compgen -G "$d/libggml*.so*" >/dev/null 2>&1; then
      printf '%s\n' "$d"
      return 0
    fi
  done
  found="$(find "$LLAMA_CPP_DIR/build" /usr/local/lib /usr/local/lib64 /usr/lib /usr/lib64 \
    -maxdepth 5 \( -name 'libllama-server-impl.so*' -o -name 'libllama.so*' -o -name 'libggml*.so*' \) \
    -print -quit 2>/dev/null || true)"
  if [ -n "$found" ]; then
    dirname "$found"
    return 0
  fi
  return 1
}

register_llama_lib_path() {
  local libdir="$1"
  [ -n "$libdir" ] || return 0
  if is_dry; then
    info "[dry-run] would register $libdir in /etc/ld.so.conf.d/arch-ai-llama.conf + ldconfig"
    return 0
  fi
  install -d -m 755 /etc/ld.so.conf.d
  printf '%s\n' "$libdir" > /etc/ld.so.conf.d/arch-ai-llama.conf
  chmod 644 /etc/ld.so.conf.d/arch-ai-llama.conf
  # Migrate the filename written by earlier installer versions.
  rm -f /etc/ld.so.conf.d/llama-cpp.conf
  ldconfig 2>/dev/null || true
}

llama_server_works() {
  local rt="$1" libdir="${2:-}" ld_path
  [ -x "$rt" ] || return 1
  ld_path="${libdir:+$libdir:}/usr/local/lib:/usr/local/lib64:/opt/cuda/lib64:/opt/rocm/lib"
  LD_LIBRARY_PATH="$ld_path${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" \
    "$rt" --version >/dev/null 2>&1
}

find_working_llama_runtime() {
  local libdir="${1:-}" cand
  local -a cands=("$LLAMA_CPP_DIR/llama-server" /usr/local/bin/llama-server)
  if have llama-server; then
    cands+=("$(command -v llama-server)")
  fi
  for cand in "${cands[@]}"; do
    [ -n "$cand" ] || continue
    [ -x "$cand" ] || continue
    if llama_server_works "$cand" "$libdir"; then
      printf '%s\n' "$cand"
      return 0
    fi
  done
  return 1
}

build_llama_cpp() {
  if [ "$SKIP_LLAMA_CPP" = "1" ] || [ -n "$MOCK_GPU_TYPE" ]; then
    if [ -x "$LLAMA_CPP_DIR/llama-server" ] || [ -x /usr/local/bin/llama-server ] || have llama-server; then
      ok "llama-server already present — skipping build"
      return 0
    fi
    warn "llama.cpp build skipped (mock/VM mode) — llama-swap will start without a runtime"
    return 0
  fi

  # Reuse an existing runtime only when it actually survives `--version`.
  # This also repairs an install whose libraries exist but were never
  # registered with the dynamic loader (libllama-server-impl.so missing).
  local existing_libdir existing_runtime
  existing_libdir="$(detect_llama_lib_dir_local || true)"
  if [ -n "$existing_libdir" ]; then
    LLAMA_CPP_LIB_DIR="$existing_libdir"
    register_llama_lib_path "$existing_libdir"
  fi
  existing_runtime="$(find_working_llama_runtime "$existing_libdir" || true)"
  if [ -n "$existing_runtime" ]; then
    ok "llama-server already working ($existing_runtime) — skipping build"
    if [ "$existing_runtime" != "$LLAMA_CPP_DIR/llama-server" ] \
       && [ -x /usr/local/bin/llama-server ] \
       && [ ! -e "$LLAMA_CPP_DIR/llama-server" ] && ! is_dry; then
      mkdir -p "$LLAMA_CPP_DIR"
      ln -sfn /usr/local/bin/llama-server "$LLAMA_CPP_DIR/llama-server"
    fi
    return 0
  fi
  if [ -x "$LLAMA_CPP_DIR/llama-server" ] || [ -x /usr/local/bin/llama-server ] || have llama-server; then
    warn "existing llama-server failed --version (libllama-server-impl.so?) — rebuilding llama.cpp"
  fi

  ensure_llama_build_deps
  log "building llama.cpp (this can take 10-40 min on first install)"
  if [ ! -d "$LLAMA_CPP_DIR/.git" ] && [ ! -f "$LLAMA_CPP_DIR/CMakeLists.txt" ]; then
    if [ -d "$LLAMA_CPP_DIR" ] && \
       [ -n "$(find "$LLAMA_CPP_DIR" -mindepth 1 -maxdepth 1 ! -name 'llama-server' -print -quit 2>/dev/null || true)" ]; then
      die "existing directory $LLAMA_CPP_DIR is not a llama.cpp source checkout — move it aside and re-run ./install.sh"
    fi
    if ! is_dry && [ -e "$LLAMA_CPP_DIR/llama-server" ]; then
      rm -f "$LLAMA_CPP_DIR/llama-server"
    fi
    run git clone --depth=1 https://github.com/ggml-org/llama.cpp.git "$LLAMA_CPP_DIR"
    run chown -R "$TARGET_USER:$TARGET_GROUP" "$LLAMA_CPP_DIR"
  elif [ ! -d "$LLAMA_CPP_DIR/.git" ]; then
    info "using existing llama.cpp source tree: $LLAMA_CPP_DIR"
  fi
  local cmake_args=(-B build -DCMAKE_BUILD_TYPE=Release -DLLAMA_CURL=ON)
  # The installed binary lives in /usr/local/bin while its shared libs
  # (libllama-server-impl.so, libllama.so, libggml*.so) go to /usr/local/lib.
  # Bake a sane install rpath so the binary also works before ldconfig runs.
  cmake_args+=(-DCMAKE_INSTALL_RPATH=/usr/local/lib:/usr/local/lib64 -DCMAKE_INSTALL_RPATH_USE_LINK_PATH=ON)
  case "$GPU_VENDOR" in
    NVIDIA) cmake_args+=(-DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=native) ;;
    AMD)
      if [ "$AMD_BACKEND" = "rocm" ]; then
        cmake_args+=(-DGGML_HIP=ON)
      else
        cmake_args+=(-DGGML_VULKAN=ON)
      fi ;;
    *)      cmake_args+=(-DGGML_NATIVE=ON) ;;
  esac
  run runuser -u "$TARGET_USER" -- bash -lc "cd '$LLAMA_CPP_DIR' && cmake ${cmake_args[*]} && cmake --build build --config Release -j\"\$(nproc)\""
  # Install binaries + shared libs system-wide, register the lib directory with
  # the dynamic loader, then expose the repo-relative path expected by
  # install-llama-swap-root.sh.
  if ! is_dry; then
    ( cd "$LLAMA_CPP_DIR" && cmake --install build )
    if [ -x /usr/local/bin/llama-server ]; then
      ln -sfn /usr/local/bin/llama-server "$LLAMA_CPP_DIR/llama-server"
    else
      ln -sfn "$LLAMA_CPP_DIR/build/bin/llama-server" "$LLAMA_CPP_DIR/llama-server" 2>/dev/null || true
    fi
    local libdir runtime
    libdir="$(detect_llama_lib_dir_local || true)"
    LLAMA_CPP_LIB_DIR="$libdir"
    register_llama_lib_path "$libdir"
    runtime="/usr/local/bin/llama-server"
    [ -x "$runtime" ] || runtime="$LLAMA_CPP_DIR/llama-server"
    local ld_path="${libdir:+$libdir:}/usr/local/lib:/usr/local/lib64:/opt/cuda/lib64:/opt/rocm/lib"
    if ! LD_LIBRARY_PATH="$ld_path" "$runtime" --version >/dev/null 2>&1; then
      die "llama-server --version ยังไม่ผ่าน (libllama-server-impl.so?) — lib dir: ${libdir:-<not found>} (แก้แล้วรัน ./install.sh --stages=03 ใหม่)"
    fi
    ok "llama-server --version ผ่าน (shared libs: ${libdir:-system})"
  fi
}

build_llama_cpp

# --- llama-swap -----------------------------------------------------------
install_llama_swap_bin() {
  if [ -x "$LLAMA_SWAP_BIN" ]; then
    ok "llama-swap binary present: $LLAMA_SWAP_BIN"
    return 0
  fi
  # Reuse an already installed binary on update runs (repo bin/ is ignored and
  # may not exist in a fresh checkout of an existing machine).
  local sys_swap=""
  if [ -x /usr/local/bin/llama-swap ]; then
    sys_swap=/usr/local/bin/llama-swap
  elif have llama-swap; then
    sys_swap="$(command -v llama-swap)"
  fi
  if [ -n "$sys_swap" ]; then
    if is_dry; then
      info "[dry-run] would reuse existing $sys_swap as $LLAMA_SWAP_BIN"
      return 0
    fi
    ensure_target_dir "$INSTALL_DIR/bin" 755
    install -m 755 "$sys_swap" "$LLAMA_SWAP_BIN"
    chown "$TARGET_USER:$TARGET_GROUP" "$LLAMA_SWAP_BIN"
    ok "llama-swap binary staged from $sys_swap: $LLAMA_SWAP_BIN"
    return 0
  fi
  log "downloading llama-swap release"
  if is_dry; then info "[dry-run] would download llama-swap linux_amd64"; return 0; fi
  ensure_target_dir "$INSTALL_DIR/bin" 755
  local api url tmp
  api="https://api.github.com/repos/mostlygeek/llama-swap/releases/latest"
  url="$(curl -fsSL "$api" 2>/dev/null | jq -r '.assets[]? | select(.name|test("linux_(amd64|x86_64)")) | .browser_download_url' | head -1)"
  if [ -z "$url" ] || [ "$url" = "null" ]; then
    warn "could not resolve llama-swap release asset — install it manually into $LLAMA_SWAP_BIN"
    return 0
  fi
  tmp="$(mktemp -d /tmp/llama-swap.XXXXXX)"
  if ! curl -fsSL "$url" -o "$tmp/pkg.tar.gz"; then
    warn "download failed: $url"; rm -rf "$tmp"; return 0
  fi
  tar -xzf "$tmp/pkg.tar.gz" -C "$tmp"
  local found
  found="$(find "$tmp" -maxdepth 2 -type f -name 'llama-swap' | head -1)"
  if [ -n "$found" ]; then
    install -m 755 "$found" "$LLAMA_SWAP_BIN"
    chown "$TARGET_USER:$TARGET_GROUP" "$LLAMA_SWAP_BIN"
    ok "llama-swap installed: $("$LLAMA_SWAP_BIN" -version 2>/dev/null | head -1 || true)"
  else
    warn "llama-swap binary not found in archive"
  fi
  rm -rf "$tmp"
}

install_llama_swap_bin

LLAMA_SWAP_BIN_READY=0
if [ -x "$LLAMA_SWAP_BIN" ] || [ -x /usr/local/bin/llama-swap ] || have llama-swap; then
  LLAMA_SWAP_BIN_READY=1
fi
LLAMA_RUNTIME_READY=0
if [ -x "$LLAMA_CPP_DIR/llama-server" ] || [ -x /usr/local/bin/llama-server ] || have llama-server; then
  LLAMA_RUNTIME_READY=1
fi
if [ "$LLAMA_SWAP_BIN_READY" = "1" ] && [ "$LLAMA_RUNTIME_READY" = "1" ]; then
  log "installing/updating llama-swap system files + limited sudoers"
  if is_dry; then
    info "[dry-run] would run install-llama-swap-root.sh (sync unit, sync helper, lib path, systemd daemon-reload)"
  else
    LLAMA_SWAP_RUNTIME_SEL="$(find_working_llama_runtime "${LLAMA_CPP_LIB_DIR:-}" || true)"
    [ -n "$LLAMA_SWAP_RUNTIME_SEL" ] || LLAMA_SWAP_RUNTIME_SEL="$LLAMA_CPP_DIR/llama-server"
    LLAMA_SWAP_USER="$TARGET_USER" \
    LLAMA_SWAP_BASE_DIR="$INSTALL_DIR" \
    LLAMA_SWAP_MODELS_DIR="$MODELS_ROOT" \
    LLAMA_SWAP_MODELS_ROOT="$MODELS_ROOT" \
    LLAMA_SWAP_RUNTIME="$LLAMA_SWAP_RUNTIME_SEL" \
    LLAMA_SWAP_LIB_DIR="${LLAMA_CPP_LIB_DIR:-}" \
      bash "$INSTALL_DIR/install-llama-swap-root.sh"
  fi
else
  warn "llama-swap service not installed (missing binary or llama-server runtime)"
fi

fi  # COMPONENTS_ONLY

# --- optional components ---------------------------------------------------
# Ollama, Open WebUI, ComfyUI, OpenRGB, Strata, Tailscale and Cloudflare are
# OPTIONAL and OFF by default. Enable with: --with-openwebui / --with-comfyui /
# --with-openrgb / --with-strata / --with-tailscale / --with-cloudflare or
# env INSTALL_* =1.
INSTALL_OLLAMA="${INSTALL_OLLAMA:-0}"
INSTALL_OPENWEBUI="${INSTALL_OPENWEBUI:-0}"
INSTALL_COMFYUI="${INSTALL_COMFYUI:-0}"
INSTALL_OPENRGB="${INSTALL_OPENRGB:-0}"
INSTALL_STRATA="${INSTALL_STRATA:-0}"
INSTALL_TAILSCALE="${INSTALL_TAILSCALE:-0}"
INSTALL_CLOUDFLARE="${INSTALL_CLOUDFLARE:-0}"
STRATA_UPDATE="${STRATA_UPDATE:-0}"
UPDATE_OLLAMA="${UPDATE_OLLAMA:-0}"
UPDATE_OPENWEBUI="${UPDATE_OPENWEBUI:-0}"
UPDATE_COMFYUI="${UPDATE_COMFYUI:-0}"
UPDATE_OPENRGB="${UPDATE_OPENRGB:-0}"
UPDATE_TAILSCALE="${UPDATE_TAILSCALE:-0}"
UPDATE_CLOUDFLARE="${UPDATE_CLOUDFLARE:-0}"
STRATA_PORT="${STRATA_PORT:-8080}"

# --- shared helpers (Strata) -------------------------------------------------
export PATH="$TARGET_HOME/.local/bin:$PATH"
run_as_target() {
  if [ "$(id -u)" -eq 0 ] && [ "$TARGET_USER" != "$(id -un)" ]; then
    run runuser -u "$TARGET_USER" -- "$@"
  else
    run "$@"
  fi
}
STRATA_BIN="${STRATA_BIN:-$TARGET_HOME/.local/bin/strata}"
case "$STRATA_BIN" in
  "~"/*) STRATA_BIN="$TARGET_HOME/${STRATA_BIN#\~/}" ;;
esac
STRATA_INSTALLER_URL="${STRATA_INSTALLER_URL:-https://github.com/Niko1221/Strata/releases/latest/download/install.sh}"

find_strata_bin() {
  local cand
  for cand in "$STRATA_BIN" "$TARGET_HOME/.local/bin/strata"; do
    [ -n "$cand" ] || continue
    if [ -x "$cand" ]; then printf '%s\n' "$cand"; return 0; fi
  done
  if have strata; then command -v strata; return 0; fi
  return 1
}

if [ "$UNINSTALL_ANY" != "1" ]; then

# --- Ollama (optional) ------------------------------------------------------
section "ollama (optional)"
if [ "$INSTALL_OLLAMA" != "1" ]; then
  if have ollama; then
    ok "ollama already present — kept (optional, skipped)"
  else
    info "Ollama skipped (optional) — enable with INSTALL_OLLAMA=1"
  fi
else
  if have ollama; then
    if [ "$UPDATE_OLLAMA" = "1" ]; then
      if is_dry; then
        info "[dry-run] would update ollama (pacman/AUR) and restart ollama.service if active"
      else
        if pacman -Si ollama >/dev/null 2>&1; then
          pac_install ollama
        else
          aur_install ollama
        fi
        have ollama && ok "Ollama updated: $(command -v ollama)" || warn "Ollama update failed"
        if systemctl is-active --quiet ollama; then
          run systemctl try-restart ollama || warn "could not restart ollama.service"
        fi
      fi
    else
      ok "ollama already installed: $(command -v ollama)"
    fi
  elif is_dry; then
    info "[dry-run] would install ollama (pacman/AUR) and enable ollama.service"
  else
    if pacman -Si ollama >/dev/null 2>&1; then
      pac_install ollama
    else
      aur_install ollama
    fi
    have ollama && ok "Ollama installed: $(command -v ollama)" || warn "Ollama still missing after install"
  fi
  if have ollama; then
    if is_dry; then
      info "[dry-run] would enable ollama.service (start only if inactive)"
    else
      run systemctl enable ollama 2>/dev/null || true
      if ! systemctl is-active --quiet ollama; then
        run systemctl start ollama || warn "could not start ollama.service"
      fi
    fi
  fi
fi

# --- Open WebUI (optional) --------------------------------------------------
section "open webui (optional, docker)"
OPENWEBUI_PORT="${OPENWEBUI_PORT:-3000}"
OPENWEBUI_IMAGE="${OPENWEBUI_IMAGE:-ghcr.io/open-webui/open-webui:main}"
openwebui_start_container() {
  run docker run -d --name open-webui --restart unless-stopped \
    -p "$OPENWEBUI_PORT:8080" \
    --add-host=host.docker.internal:host-gateway \
    -e OPENAI_API_BASE_URL="http://host.docker.internal:1234/v1" \
    -e OPENAI_API_KEY="local-llama-swap" \
    -e ENABLE_OLLAMA_API=false \
    -e ENABLE_OPENAI_API=true \
    -e WEBUI_SECRET_KEY="$JWT_SECRET" \
    -e DEFAULT_LOCALE=th-TH \
    -e ENABLE_IMAGE_GENERATION=true \
    -e IMAGE_GENERATION_ENGINE=comfyui \
    -e COMFYUI_BASE_URL="http://host.docker.internal:8188" \
    -v open-webui:/app/backend/data \
    "$OPENWEBUI_IMAGE"
}
if [ "$INSTALL_OPENWEBUI" != "1" ]; then
  if have docker && docker inspect open-webui >/dev/null 2>&1; then
    ok "open-webui container already present — kept (optional, skipped)"
  else
    info "Open WebUI skipped (optional) — enable with --with-openwebui / INSTALL_OPENWEBUI=1"
  fi
else
  env_ensure JWT_SECRET random "$ENV_FILE"
  JWT_SECRET="$(env_get JWT_SECRET "$ENV_FILE" 2>/dev/null || true)"
  [ -n "$JWT_SECRET" ] || JWT_SECRET="change-me"

  if ! have docker; then
    warn "docker missing — stage 02 must run first"
  elif docker inspect open-webui >/dev/null 2>&1; then
    if [ "$UPDATE_OPENWEBUI" = "1" ]; then
      if is_dry; then
        info "[dry-run] would docker pull $OPENWEBUI_IMAGE and recreate open-webui (volume kept) on :$OPENWEBUI_PORT"
      elif run docker pull "$OPENWEBUI_IMAGE"; then
        run docker rm -f open-webui
        openwebui_start_container
        ok "open-webui updated on :$OPENWEBUI_PORT (data volume kept)"
      else
        warn "docker pull failed — existing open-webui container kept"
      fi
    else
      ok "open-webui container already exists (restart policy kept)"
      run docker update --restart unless-stopped open-webui || true
    fi
  elif is_dry; then
    info "[dry-run] would pull $OPENWEBUI_IMAGE and run container on :$OPENWEBUI_PORT"
  else
    run docker pull "$OPENWEBUI_IMAGE"
    openwebui_start_container
    ok "open-webui container started on :$OPENWEBUI_PORT"
  fi
fi

# --- ComfyUI (optional) -----------------------------------------------------
section "comfyui (optional)"
COMFYUI_DIR="${COMFYUI_DIR:-$TARGET_HOME/model local ai/ComfyUI}"
case "$COMFYUI_DIR" in
  "~") COMFYUI_DIR="$TARGET_HOME" ;;
  "~/"*) COMFYUI_DIR="$TARGET_HOME/${COMFYUI_DIR#\~/}" ;;
esac
ensure_comfyui_dirs() {
  local sub
  for sub in models models/checkpoints models/diffusion_models models/unet \
             models/text_encoders models/clip models/vae models/loras \
             input output temp custom_nodes; do
    ensure_target_dir "$COMFYUI_DIR/$sub" 755
  done
}
if [ "$INSTALL_COMFYUI" != "1" ]; then
  if [ -f "${COMFYUI_DIR}/main.py" ]; then
    ok "ComfyUI already present — kept (optional, skipped)"
  else
    info "ComfyUI skipped (optional) — enable with --with-comfyui / INSTALL_COMFYUI=1"
  fi
else
  COMFYUI_PARENT="$(dirname "$COMFYUI_DIR")"
  UNIT_DIR="$TARGET_HOME/.config/systemd/user"
  UNIT_FILE="$UNIT_DIR/comfyui.service"
  if [ -f "$COMFYUI_DIR/main.py" ]; then
    if [ "$UPDATE_COMFYUI" = "1" ]; then
      if is_dry; then
        info "[dry-run] would update ComfyUI (git pull --ff-only + pip install -r requirements.txt) in $COMFYUI_DIR"
      elif [ ! -d "$COMFYUI_DIR/.git" ]; then
        warn "ComfyUI directory is not a git checkout — update skipped: $COMFYUI_DIR"
      elif [ ! -x "$COMFYUI_DIR/venv/bin/python" ]; then
        warn "ComfyUI venv missing — update skipped: $COMFYUI_DIR/venv"
      elif run runuser -u "$TARGET_USER" -- git -C "$COMFYUI_DIR" pull --ff-only; then
        if run runuser -u "$TARGET_USER" -- "$COMFYUI_DIR/venv/bin/python" -m pip install -r "$COMFYUI_DIR/requirements.txt"; then
          ok "ComfyUI updated — restart comfyui.service if it is running"
        else
          warn "ComfyUI code pulled but dependency install failed"
        fi
      else
        warn "ComfyUI git pull failed — existing installation kept"
      fi
    else
      ok "ComfyUI already present: $COMFYUI_DIR"
    fi
  elif is_dry; then
    info "[dry-run] would clone ComfyUI into $COMFYUI_DIR, create venv and pip install requirements.txt (+ torch if missing)"
  else
    have git || die "git is required to install ComfyUI"
    install -d -o "$TARGET_USER" -g "$TARGET_GROUP" -m 755 "$COMFYUI_PARENT"
    run runuser -u "$TARGET_USER" -- git clone --depth=1 https://github.com/comfyanonymous/ComfyUI.git "$COMFYUI_DIR"
    run runuser -u "$TARGET_USER" -- python3 -m venv "$COMFYUI_DIR/venv"
    run runuser -u "$TARGET_USER" -- env COMFYUI_DIR="$COMFYUI_DIR" bash -lc '
      cd "$COMFYUI_DIR" &&
      venv/bin/python -m pip install --upgrade pip wheel setuptools &&
      venv/bin/pip install -r requirements.txt &&
      (venv/bin/python -c "import torch" 2>/dev/null || venv/bin/pip install torch torchvision torchaudio)
    '
    ok "ComfyUI installed: $COMFYUI_DIR"
  fi
  ensure_comfyui_dirs
  if is_dry; then
    info "[dry-run] would install user unit $UNIT_FILE (not enabled)"
  else
    install -d -o "$TARGET_USER" -g "$TARGET_GROUP" -m 755 "$UNIT_DIR"
    cat > "$UNIT_FILE" <<EOF
[Unit]
Description=ComfyUI local image generation server
After=network.target

[Service]
Type=simple
WorkingDirectory=$COMFYUI_DIR
ExecStart="$COMFYUI_DIR/venv/bin/python" "$COMFYUI_DIR/main.py" --listen 0.0.0.0 --port 8188 --disable-auto-launch --disable-smart-memory
Restart=on-failure
RestartSec=5
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=default.target
EOF
    chown "$TARGET_USER:$TARGET_GROUP" "$UNIT_FILE"
    chmod 644 "$UNIT_FILE"
    info "ComfyUI unit staged (not enabled): enable with systemctl --user enable --now comfyui.service"
  fi
fi

# --- OpenRGB (optional) ------------------------------------------------------
section "openrgb (optional)"
if [ "$INSTALL_OPENRGB" != "1" ]; then
  if have openrgb; then
    ok "openrgb already present — kept (optional, skipped)"
  else
    info "OpenRGB skipped (optional) — enable with --with-openrgb / INSTALL_OPENRGB=1"
  fi
else
  if have openrgb; then
    if [ "$UPDATE_OPENRGB" = "1" ]; then
      if is_dry; then
        info "[dry-run] would update openrgb (pacman/AUR); user unit rgb-off.service kept"
      else
        if pacman -Si openrgb >/dev/null 2>&1; then
          pac_install openrgb
        else
          aur_install openrgb
        fi
        have openrgb && ok "OpenRGB updated: $(command -v openrgb)" || warn "OpenRGB update failed"
      fi
    else
      ok "openrgb already installed: $(command -v openrgb)"
    fi
  elif is_dry; then
    info "[dry-run] would install openrgb (pacman/AUR) and user unit rgb-off.service"
  else
    if pacman -Si openrgb >/dev/null 2>&1; then
      pac_install openrgb
    else
      aur_install openrgb
    fi
    if have openrgb; then
      ok "OpenRGB installed: $(command -v openrgb)"
    else
      warn "OpenRGB not installed — RGB card will stay hidden in the dashboard"
    fi
  fi
  ensure_i2c_openrgb_ready
  RGB_UNIT_DIR="$TARGET_HOME/.config/systemd/user"
  RGB_UNIT_FILE="$RGB_UNIT_DIR/rgb-off.service"
  RGB_OFF_SCRIPT="$INSTALL_DIR/rgb-off.sh"
  if is_dry; then
    info "[dry-run] would install user unit $RGB_UNIT_FILE (ExecStart=$RGB_OFF_SCRIPT)"
  else
    install -d -o "$TARGET_USER" -g "$TARGET_GROUP" -m 755 "$RGB_UNIT_DIR"
    [ -f "$RGB_OFF_SCRIPT" ] && chmod +x "$RGB_OFF_SCRIPT" || true
    [ -f "$INSTALL_DIR/rgb-on.sh" ] && chmod +x "$INSTALL_DIR/rgb-on.sh" || true
    cat > "$RGB_UNIT_FILE" <<EOF
[Unit]
Description=Turn off RGB lighting at boot (OpenRGB)
After=network.target

[Service]
Type=oneshot
ExecStart=$RGB_OFF_SCRIPT
RemainAfterExit=yes

[Install]
WantedBy=default.target
EOF
    chown "$TARGET_USER:$TARGET_GROUP" "$RGB_UNIT_FILE"
    chmod 644 "$RGB_UNIT_FILE"
    runuser -u "$TARGET_USER" -- systemctl --user daemon-reload >/dev/null 2>&1 || true
    runuser -u "$TARGET_USER" -- systemctl --user enable rgb-off.service >/dev/null 2>&1 || true
    ok "rgb-off.service staged for $TARGET_USER (enabled at boot)"
  fi
fi

# --- Tailscale (optional) ----------------------------------------------------
section "tailscale (optional)"
ensure_tailscale_ready() {
  if is_dry; then
    info "[dry-run] would enable/start tailscaled.service and run: sudo tailscale set --operator=$TARGET_USER"
    return 0
  fi
  if svc_exists tailscaled.service; then
    run systemctl enable tailscaled.service >/dev/null 2>&1 || true
    if ! systemctl is-active --quiet tailscaled.service; then
      run systemctl start tailscaled.service || warn "could not start tailscaled.service"
    fi
  else
    warn "tailscaled.service not found — package install may be incomplete"
  fi
  if have tailscale; then
    ensure_tailscale_operator || true
  fi
}
if [ "$INSTALL_TAILSCALE" != "1" ]; then
  if have tailscale; then
    ok "tailscale already present — kept (optional, skipped)"
  else
    info "Tailscale skipped (optional) — enable with --with-tailscale / INSTALL_TAILSCALE=1"
  fi
else
  if have tailscale; then
    if [ "$UPDATE_TAILSCALE" = "1" ]; then
      if is_dry; then
        info "[dry-run] would update tailscale (pacman/AUR) and try-restart tailscaled.service"
      else
        if pacman -Si tailscale >/dev/null 2>&1; then
          pac_install tailscale
        else
          aur_install tailscale
        fi
        have tailscale && ok "Tailscale updated: $(command -v tailscale)" || warn "Tailscale update failed"
        if systemctl is-active --quiet tailscaled; then
          run systemctl try-restart tailscaled || warn "could not restart tailscaled.service"
        fi
      fi
    else
      ok "tailscale already installed: $(command -v tailscale)"
    fi
  elif is_dry; then
    info "[dry-run] would install tailscale (pacman/AUR)"
  else
    if pacman -Si tailscale >/dev/null 2>&1; then
      pac_install tailscale
    else
      aur_install tailscale
    fi
    if have tailscale; then
      ok "Tailscale installed: $(command -v tailscale)"
    else
      warn "Tailscale not installed — install it with: sudo pacman -Syu --needed tailscale"
    fi
  fi
  if is_dry || have tailscale; then
    ensure_tailscale_ready
  fi
fi

# --- Cloudflare Tunnel (optional) -------------------------------------------
section "cloudflare (optional)"
ensure_cloudflare_ready() {
  local token="${CLOUDFLARE_TUNNEL_TOKEN:-}"
  if is_dry; then
    if [ -n "$token" ]; then
      info "[dry-run] would write /etc/cloudflared/token (0600) and enable/start cloudflared.service"
    else
      info "[dry-run] would enable/start cloudflared.service if a token/config is configured (set CLOUDFLARE_TUNNEL_TOKEN to run a token tunnel)"
    fi
    return 0
  fi
  if [ -n "$token" ]; then
    install -d -m 700 /etc/cloudflared
    local old_umask
    old_umask="$(umask)"
    umask 077
    printf '%s\n' "$token" > /etc/cloudflared/token
    umask "$old_umask"
    chmod 600 /etc/cloudflared/token
    ok "Cloudflare tunnel token written: /etc/cloudflared/token (0600)"
  fi
  local cf_bin="${CLOUDFLARED_BIN:-}"
  if [ -z "$cf_bin" ] || [ ! -x "$cf_bin" ]; then
    cf_bin="$(command -v cloudflared 2>/dev/null || true)"
  fi
  if [ -n "$cf_bin" ] && [ -x "$cf_bin" ]; then
    cloudflared_ensure_unit "$cf_bin" /etc/cloudflared/token
  fi
  if svc_exists cloudflared.service; then
    if [ -n "$token" ] || [ -s /etc/cloudflared/token ] || [ -s /etc/cloudflared/config.yml ]; then
      run systemctl enable cloudflared.service >/dev/null 2>&1 || true
      if ! systemctl is-active --quiet cloudflared.service; then
        run systemctl start cloudflared.service || warn "could not start cloudflared.service"
      fi
    else
      info "cloudflared installed — set CLOUDFLARE_TUNNEL_TOKEN or /etc/cloudflared/config.yml then enable cloudflared.service"
    fi
  else
    warn "cloudflared.service not found — package install may be incomplete"
  fi
}
if [ "$INSTALL_CLOUDFLARE" != "1" ]; then
  if have cloudflared; then
    ok "cloudflared already present — kept (optional, skipped)"
  else
    info "Cloudflare skipped (optional) — enable with --with-cloudflare / INSTALL_CLOUDFLARE=1"
  fi
else
  if have cloudflared; then
    if [ "$UPDATE_CLOUDFLARE" = "1" ]; then
      if is_dry; then
        info "[dry-run] would update cloudflared (pacman/AUR) and try-restart cloudflared.service"
      else
        if pacman -Si cloudflared >/dev/null 2>&1; then
          pac_install cloudflared
        else
          aur_install cloudflared
        fi
        have cloudflared && ok "cloudflared updated: $(command -v cloudflared)" || warn "cloudflared update failed"
        if systemctl is-active --quiet cloudflared.service; then
          run systemctl try-restart cloudflared.service || warn "could not restart cloudflared.service"
        fi
      fi
    else
      ok "cloudflared already installed: $(command -v cloudflared)"
    fi
  elif is_dry; then
    info "[dry-run] would install cloudflared (pacman/AUR)"
  else
    if pacman -Si cloudflared >/dev/null 2>&1; then
      pac_install cloudflared
    else
      aur_install cloudflared
    fi
    if have cloudflared; then
      ok "Cloudflare cloudflared installed: $(command -v cloudflared)"
    else
      warn "cloudflared not installed — install it with: sudo pacman -Syu --needed cloudflared"
    fi
  fi
  if is_dry || have cloudflared; then
    ensure_cloudflare_ready
  fi
fi

# --- Strata (optional backend, separate port) -------------------------------
section "strata (optional backend, port=$STRATA_PORT)"
STRATA_EXISTING="$(find_strata_bin || true)"
if [ "$INSTALL_STRATA" != "1" ] && [ "$STRATA_UPDATE" != "1" ]; then
  if [ -n "$STRATA_EXISTING" ]; then
    ok "strata already present — kept (optional, skipped): $STRATA_EXISTING"
  else
    info "Strata skipped (optional) — enable with --with-strata / INSTALL_STRATA=1"
  fi
elif [ -n "$STRATA_EXISTING" ]; then
  STRATA_VERSION="$("$STRATA_EXISTING" --version 2>/dev/null | head -1 || true)"
  ok "strata already present: $STRATA_EXISTING${STRATA_VERSION:+ ($STRATA_VERSION)}"
  if [ "$STRATA_UPDATE" = "1" ] || [ "$INSTALL_STRATA" = "1" ]; then
    if is_dry; then
      info "[dry-run] would run: strata update --yes (updates engine/components only, no model load)"
    elif run_as_target env \
        HOME="$TARGET_HOME" \
        PATH="$TARGET_HOME/.local/bin:$PATH" \
        "$STRATA_EXISTING" update --yes; then
      ok "strata update complete (port kept separate: $STRATA_PORT)"
    else
      warn "strata update failed — existing installation kept"
    fi
  else
    info "kept existing installation (use --with-strata or Components → Update to update)"
  fi
elif [ "$STRATA_UPDATE" = "1" ] && [ "$INSTALL_STRATA" != "1" ]; then
  warn "Strata not installed — cannot update (enable with --with-strata / INSTALL_STRATA=1)"
elif [ "$INSTALL_STRATA" = "1" ]; then
  if is_dry; then
    info "[dry-run] would download $STRATA_INSTALLER_URL and run it as $TARGET_USER"
    info "[dry-run] installs Strata Terminal into $TARGET_HOME/.local/share/strata + ~/.local/bin/strata (no model download/load)"
    info "[dry-run] default separate port for 'strata serve --port' is $STRATA_PORT"
  elif ! have curl; then
    warn "curl is required to install Strata"
  else
    STRATA_TMP="$(mktemp -d /tmp/strata-install.XXXXXX)"
    if [ "$(id -u)" -eq 0 ] && [ "$TARGET_USER" != "$(id -un)" ]; then
      chown "$TARGET_USER:$TARGET_GROUP" "$STRATA_TMP"
    fi
    if run curl -fsSL --connect-timeout 15 --max-time 120 \
        "$STRATA_INSTALLER_URL" -o "$STRATA_TMP/install.sh"; then
      if run_as_target env \
          HOME="$TARGET_HOME" \
          PATH="$TARGET_HOME/.local/bin:$PATH" \
          sh "$STRATA_TMP/install.sh"; then
        ok "Strata Terminal installer finished"
      else
        warn "Strata installer failed — rerun ./install.sh --with-strata to retry"
      fi
    else
      warn "could not download Strata installer: $STRATA_INSTALLER_URL"
    fi
    rm -rf "$STRATA_TMP"
    STRATA_NOW="$(find_strata_bin || true)"
    if [ -n "$STRATA_NOW" ]; then
      ok "strata installed: $STRATA_NOW (port $STRATA_PORT; no models loaded)"
    else
      warn "Strata binary still missing — install manually from https://github.com/Niko1221/Strata"
    fi
  fi
fi

fi  # UNINSTALL_ANY != 1

# --- uninstall optional components -------------------------------------------
if [ "$UNINSTALL_ANY" = "1" ]; then
  remove_pacman_pkg() {
    local pkg="$1"
    if is_dry; then
      info "[dry-run] would remove package $pkg (pacman/AUR)"
      return 0
    fi
    if have pacman && pacman -Q "$pkg" >/dev/null 2>&1; then
      run pacman -R --noconfirm "$pkg" || warn "could not remove package: $pkg"
    elif have "$pkg"; then
      warn "$pkg binary is not owned by pacman — remove manually: $(command -v "$pkg")"
    else
      info "package not installed: $pkg"
    fi
  }
  uninstall_user_systemctl() {
    if ! have systemctl; then return 0; fi
    if [ "$(id -u)" -eq 0 ] && [ "$TARGET_USER" != "$(id -un)" ]; then
      runuser -u "$TARGET_USER" -- systemctl --user "$@" >/dev/null 2>&1 || true
    else
      systemctl --user "$@" >/dev/null 2>&1 || true
    fi
  }

  if [ "$UNINSTALL_OLLAMA" = "1" ]; then
    section "ollama (uninstall)"
    if is_dry; then
      info "[dry-run] would disable/stop ollama.service and remove ollama package (models kept)"
    else
      systemctl disable --now ollama.service >/dev/null 2>&1 || systemctl stop ollama.service >/dev/null 2>&1 || true
      remove_pacman_pkg ollama
      ok "Ollama removed (model files kept)"
    fi
  fi

  if [ "$UNINSTALL_OPENWEBUI" = "1" ]; then
    section "open webui (uninstall)"
    if is_dry; then
      info "[dry-run] would docker rm -f open-webui (data volume open-webui kept)"
    elif have docker && docker inspect open-webui >/dev/null 2>&1; then
      run docker rm -f open-webui
      ok "open-webui container removed (data volume open-webui kept)"
    else
      info "open-webui container not found — nothing to remove"
    fi
  fi

  if [ "$UNINSTALL_COMFYUI" = "1" ]; then
    section "comfyui (uninstall)"
    COMFYUI_DIR="${COMFYUI_DIR:-$TARGET_HOME/model local ai/ComfyUI}"
    UNIT_DIR="$TARGET_HOME/.config/systemd/user"
    UNIT_FILE="$UNIT_DIR/comfyui.service"
    if is_dry; then
      info "[dry-run] would disable/stop comfyui.service and remove $UNIT_FILE + $COMFYUI_DIR"
    else
      uninstall_user_systemctl disable --now comfyui.service
      if [ -f "$UNIT_FILE" ]; then run rm -f -- "$UNIT_FILE"; fi
      uninstall_user_systemctl daemon-reload
      case "$COMFYUI_DIR" in
        ""|"/"|"$TARGET_HOME") warn "refusing to remove unsafe ComfyUI directory: '$COMFYUI_DIR'" ;;
        *)
          if [ -d "$COMFYUI_DIR" ]; then
            run rm -rf -- "$COMFYUI_DIR"
            ok "ComfyUI removed: $COMFYUI_DIR"
          else
            info "ComfyUI directory not found: $COMFYUI_DIR"
          fi ;;
      esac
    fi
  fi

  if [ "$UNINSTALL_OPENRGB" = "1" ]; then
    section "openrgb (uninstall)"
    RGB_UNIT_DIR="$TARGET_HOME/.config/systemd/user"
    RGB_UNIT_FILE="$RGB_UNIT_DIR/rgb-off.service"
    if is_dry; then
      info "[dry-run] would disable rgb-off.service, remove $RGB_UNIT_FILE and remove openrgb package"
    else
      uninstall_user_systemctl disable --now rgb-off.service
      if [ -f "$RGB_UNIT_FILE" ]; then run rm -f -- "$RGB_UNIT_FILE"; fi
      uninstall_user_systemctl daemon-reload
      remove_pacman_pkg openrgb
      ok "OpenRGB removed (rgb-off.service removed)"
    fi
  fi

  if [ "$UNINSTALL_TAILSCALE" = "1" ]; then
    section "tailscale (uninstall)"
    if is_dry; then
      info "[dry-run] would disable/stop tailscaled.service and remove tailscale package (state in /var/lib/tailscale kept)"
    else
      systemctl disable --now tailscaled.service >/dev/null 2>&1 || systemctl stop tailscaled.service >/dev/null 2>&1 || true
      remove_pacman_pkg tailscale
      ok "Tailscale removed (machine state kept in /var/lib/tailscale)"
    fi
  fi

  if [ "$UNINSTALL_CLOUDFLARE" = "1" ]; then
    section "cloudflare (uninstall)"
    if is_dry; then
      info "[dry-run] would disable/stop cloudflared.service and remove cloudflared package (config/token in /etc/cloudflared kept)"
    else
      systemctl disable --now cloudflared.service >/dev/null 2>&1 || systemctl stop cloudflared.service >/dev/null 2>&1 || true
      remove_pacman_pkg cloudflared
      ok "Cloudflare removed (config/token kept in /etc/cloudflared)"
    fi
  fi

  if [ "$UNINSTALL_STRATA" = "1" ]; then
    section "strata (uninstall)"
    if is_dry; then
      info "[dry-run] would remove Strata CLI ($STRATA_BIN or ~/.local/bin/strata), $TARGET_HOME/.local/share/strata and $TARGET_HOME/.config/strata"
      info "[dry-run] Dashboard stops only its managed Strata process; external Strata processes are never touched"
    else
      STRATA_FOUND="$(find_strata_bin || true)"
      if [ -n "$STRATA_FOUND" ]; then
        run_as_target rm -f -- "$STRATA_FOUND" || warn "could not remove $STRATA_FOUND"
      else
        info "Strata binary not found — skipping binary removal"
      fi
      for cand in "$TARGET_HOME/.local/bin/strata" "$STRATA_BIN"; do
        [ -n "$cand" ] || continue
        [ -f "$cand" ] || continue
        run_as_target rm -f -- "$cand" || true
      done
      if [ -n "$TARGET_HOME" ] && [ "$TARGET_HOME" != "/" ]; then
        for dir in "$TARGET_HOME/.local/share/strata" "$TARGET_HOME/.config/strata"; do
          if [ -d "$dir" ]; then run_as_target rm -rf -- "$dir"; fi
        done
      fi
      ok "Strata removed (external processes untouched)"
    fi
  fi
fi

ok "stage 03 complete"

#!/usr/bin/env bash
# Keep LM Studio's headless server (llmster) alive without a desktop session.
# Started by the systemd *user* unit lmstudio-headless.service.
set -u

LMS="$HOME/.lmstudio/bin/lms"
PORT="${LMS_PORT:-1234}"
BIND="${LMS_BIND:-0.0.0.0}"

export HOME="${HOME:-$(getent passwd "$(id -u)" | cut -d: -f6)}"
export PATH="$HOME/.lmstudio/bin:/usr/local/bin:/usr/bin:/bin"

log() { printf '%s %s\n' "$(date '+%F %T')" "$*"; }

start_server() {
  # llmster is the GUI-less engine used by LM Studio 0.4+
  timeout 30 "$LMS" daemon up >/dev/null 2>&1 || true

  for _ in $(seq 1 30); do
    if timeout 5 "$LMS" daemon status >/dev/null 2>&1; then
      break
    fi
    sleep 1
  done

  # --bind 0.0.0.0 lets the Open WebUI Docker container (172.17.0.1) reach it.
  timeout 60 "$LMS" server start --bind "$BIND" --port "$PORT" >/dev/null 2>&1 || true
}

stop_server() {
  timeout 20 "$LMS" server stop >/dev/null 2>&1 || true
  timeout 20 "$LMS" daemon down >/dev/null 2>&1 || true
}

trap 'log "stopping LM Studio headless"; stop_server; exit 0' TERM INT

log "starting LM Studio headless on ${BIND}:${PORT}"
start_server

while true; do
  sleep 30
  # Health-check the HTTP endpoint directly. `lms server status` writes its
  # message to stderr, which makes it awkward to parse from a service.
  if ! curl -fsS --max-time 5 "http://127.0.0.1:${PORT}/v1/models" >/dev/null 2>&1; then
    log "LM Studio server is not responding; restarting"
    start_server
  fi
done

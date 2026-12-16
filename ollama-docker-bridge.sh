#!/usr/bin/env bash
# Expose the host-only Ollama API (127.0.0.1:11434) to Docker's bridge
# (172.17.0.1:11434) so the existing Open WebUI container can reach it,
# without exposing Ollama to the whole LAN.
set -u

PORT="${OLLAMA_BRIDGE_PORT:-11434}"
TARGET="${OLLAMA_TARGET:-127.0.0.1:11434}"

# Wait for Docker's bridge interface (created when docker.service starts).
IP=""
for _ in $(seq 1 60); do
  IP=$(ip -4 -o addr show docker0 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | head -n1)
  [ -n "$IP" ] && break
  sleep 2
done

if [ -z "$IP" ]; then
  echo "docker0 bridge not found after 120s; is Docker installed/enabled?" >&2
  exit 1
fi

echo "bridging ${IP}:${PORT} -> ${TARGET}"
exec /usr/bin/socat "TCP-LISTEN:${PORT},bind=${IP},fork,reuseaddr" "TCP:${TARGET}"

#!/usr/bin/env bash
# Update Open WebUI container while keeping the existing data volume.
# Usage: ./update-openwebui.sh
set -euo pipefail

NAME="open-webui"
IMAGE="${OPENWEBUI_IMAGE:-ghcr.io/open-webui/open-webui:main}"
VOLUME="open-webui"
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="$DIR/open-webui.env"
BACKUP_DIR="$DIR/backups"
STAMP="$(date +%Y%m%d-%H%M%S)"
PACMAN_DB_LOCK="${PACMAN_DB_LOCK:-/var/lib/pacman/db.lck}"

if [ -e "$PACMAN_DB_LOCK" ] && [ "${ALLOW_PACMAN_LOCK:-0}" != "1" ]; then
  echo "==> pacman lock found ($PACMAN_DB_LOCK) — refusing to start an update mid-transaction." >&2
  echo "    Check: pgrep -a pacman || true; pgrep -a yay || true; pgrep -a paru || true" >&2
  echo "    If pacman is NOT running: sudo rm -f $PACMAN_DB_LOCK" >&2
  exit 1
fi

if [[ ! -f "$ENV_FILE" ]]; then
  echo "missing $ENV_FILE" >&2
  exit 1
fi
mkdir -p "$BACKUP_DIR"

echo "== pulling $IMAGE =="
docker pull "$IMAGE"

if docker inspect "$NAME" >/dev/null 2>&1; then
  echo "== stopping $NAME =="
  docker stop "$NAME" >/dev/null || true
  echo "== backing up volume $VOLUME -> $BACKUP_DIR/open-webui-$STAMP.tar.gz =="
  docker run --rm \
    -v "$VOLUME:/data" \
    -v "$BACKUP_DIR:/backup" \
    alpine:3.20 \
    sh -c "tar czf /backup/open-webui-$STAMP.tar.gz -C /data ."

  OLD="${NAME}-old-$STAMP"
  echo "== renaming old container to $OLD =="
  docker rename "$NAME" "$OLD"
fi

# Remove a leftover container with the target name if it was created by a
# previous failed run but is not running.
if docker inspect "$NAME" >/dev/null 2>&1; then
  echo "== removing leftover container $NAME =="
  docker rm -f "$NAME" >/dev/null
fi

echo "== starting new $NAME =="
docker run -d \
  --name "$NAME" \
  --restart always \
  -p 3000:8080 \
  -v "$VOLUME:/app/backend/data" \
  --add-host=host.docker.internal:host-gateway \
  --env-file "$ENV_FILE" \
  "$IMAGE" >/dev/null

echo "== waiting for health =="
for i in $(seq 1 60); do
  status="$(docker inspect "$NAME" --format '{{.State.Health.Status}}' 2>/dev/null || echo starting)"
  if [[ "$status" == "healthy" ]]; then
    echo "healthy"
    break
  fi
  if [[ "$status" == "unhealthy" ]]; then
    echo "container is unhealthy; recent logs:" >&2
    docker logs --tail 80 "$NAME" >&2 || true
    exit 1
  fi
  sleep 2
  printf '.'
done
echo

echo "== version =="
docker inspect "$NAME" --format '{{index .Config.Labels "org.opencontainers.image.created"}}'
docker ps --filter "name=$NAME" --format '{{.Names}} {{.Status}} {{.Ports}}'
echo "backup: $BACKUP_DIR/open-webui-$STAMP.tar.gz"

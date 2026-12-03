#!/bin/sh
set -e
# Persistent data lives in the instance directory (a Railway volume in production).
DATA_DIR="${RAILWAY_VOLUME_MOUNT_PATH:-${INSTANCE_DIR:-/app/instance}}"
mkdir -p "$DATA_DIR"
if [ "$(id -u)" = "0" ]; then
  chown -R app:app "$DATA_DIR" 2>/dev/null || true
  exec setpriv --reuid=app --regid=app --init-groups "$@"
fi
exec "$@"

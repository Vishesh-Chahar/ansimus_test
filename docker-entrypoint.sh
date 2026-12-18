#!/bin/sh
# Platform disks (Render, Fly, ...) are often mounted owned by root. Fix ownership of the data folder, then run the app as the unprivileged user.
set -e
DATA="${ANSIMUS_DATA_DIR:-/data}"
if [ "$(id -u)" = "0" ]; then
  mkdir -p "$DATA"
  chown -R app:app "$DATA" 2>/dev/null || echo "warning: could not change ownership of $DATA" >&2
  exec setpriv --reuid=app --regid=app --init-groups "$@"
fi
exec "$@"

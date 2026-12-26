#!/bin/sh
# Prepare the folders as root, then run as an ordinary user.
set -e
PUID=${PUID:-1000}
PGID=${PGID:-1000}
if [ "$(id -u)" = 0 ]; then
  for d in /db /data /data/library /data/pdfs /data/maps /data/thumbs /data/tmp /data/import /data/crawl /data/exports /data/backups /data/cache; do
    mkdir -p "$d"
    chown "$PUID:$PGID" "$d"
  done
  exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups python -m avault "$@"
fi
exec python -m avault "$@"

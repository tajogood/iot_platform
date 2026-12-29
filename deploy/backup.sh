#!/bin/sh
# Run from the DB client container. Never publish a partial backup.
set -eu
umask 077
cd "${BACKUP_DIR:-/backups}"
backup() {
  name="iot-$(date -u +%Y%m%dT%H%M%SZ).dump"
  tmp="$name.$$.partial"
  pg_dump -Fc --no-owner --no-acl -f "$tmp" || return 1
  pg_restore --list "$tmp" >/dev/null || return 1
  mv "$tmp" "$name" || return 1
  sha256sum "$name" >"$name.sha256" || return 1
  touch .last-success || return 1
  echo "Backup ready $name"
}
if [ "${1:-}" != daily ]; then backup; exit; fi
while :; do
  # A fresh database can be healthy before the application has created its schema.
  if ! psql -XAtqc "SELECT to_regclass('public.points') IS NOT NULL" | grep -qx t; then
    sleep 5
    continue
  fi
  if backup; then
    sleep 86400
  else
    echo "Database backup unavailable. Retrying in 5 minutes." >&2
    sleep 300
  fi
done

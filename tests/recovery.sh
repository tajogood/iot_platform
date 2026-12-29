#!/bin/sh
# Needs an isolated PostgreSQL 17 cluster with TimescaleDB preloaded.
set -eu
[ "${RECOVERY_TEST:-}" = yes ]
export BACKUP_DIR="$(mktemp -d)"
id="trial_$(openssl rand -hex 6)"
createdb "$id"
export PGDATABASE="$id"
psql -X -v ON_ERROR_STOP=1 -f db/init.sql >/dev/null
psql -X -v ON_ERROR_STOP=1 -c "INSERT INTO readings VALUES ('demo','test',now(),gen_random_uuid(),42,'good')" \
  -c "UPDATE rules SET trip=777 WHERE code='co2'"
sh deploy/backup.sh
file=$(basename "$BACKUP_DIR"/*.dump)
sh deploy/restore.sh "$file" "${id}_copy"
for db in "$id" "${id}_copy"; do
  [ "$(psql -XAt -d "$db" -c 'select sum(value) from readings')" = 42 ]
  [ "$(psql -XAt -d "$db" -c "select trip from rules where code='co2'")" = 777 ]
done
if sh deploy/restore.sh "$file" "$id"; then exit 1; fi
printf x >>"$BACKUP_DIR/$file"
if sh deploy/restore.sh "$file" "${id}_bad"; then exit 1; fi
echo 'Restore, existing DB guard and corruption guard passed'

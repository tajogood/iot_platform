#!/bin/sh
# Restore only into a newly created database, never overwrite a service database.
set -eu
cd "${BACKUP_DIR:-/backups}"
file=${1:?dump filename required}
dest=${2:?new database name required}
case "$file" in */*|-*|*..*) exit 2;; esac
case "$dest" in ''|*[!a-z0-9_]*|[0-9]*) exit 2;; esac
[ "${#dest}" -le 50 ]
[ -f "$file" ]
[ "$(sha256sum "$file")" = "$(cat "$file.sha256")" ] || { echo 'Checksum mismatch' >&2; exit 1; }
pg_restore --list "$file" >/dev/null
createdb --template=template0 "$dest"
export PGDATABASE="$dest"
psql -X -v ON_ERROR_STOP=1 -c 'CREATE EXTENSION IF NOT EXISTS timescaledb' -c 'SELECT timescaledb_pre_restore()'
trap 'psql -X -v ON_ERROR_STOP=1 -c "SELECT timescaledb_post_restore()"' EXIT
pg_restore --exit-on-error --no-owner --no-acl -d "$dest" "$file"
psql -X -v ON_ERROR_STOP=1 -c 'SELECT count(*) AS sensors FROM points' -c 'SELECT max(ts) AS latest FROM readings'

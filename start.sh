#!/bin/sh
set -eu
cd "$(dirname "$0")"
umask 077
if [ ! -f .env ]; then
  printf 'DB_PASSWORD=%s\nDEMO_UID=%s\nDEMO_GID=%s\n' "$(openssl rand -hex 24)" "$(id -u)" "$(id -g)" >.env
fi
sh deploy/certs.sh
docker compose up --build -d

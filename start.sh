#!/bin/sh
set -eu
cd "$(dirname "$0")"
umask 077
if [ ! -f .env ]; then
  printf 'DB_PASSWORD=%s\nDEMO_UID=%s\nDEMO_GID=%s\n' "$(openssl rand -hex 24)" "$(id -u)" "$(id -g)" >.env
fi
if ! grep -q "^READ_API_KEYS=." .env; then
  printf "\nREAD_API_KEYS=%s\n" "$(openssl rand -hex 32)" >>.env
fi
if ! grep -q "^ADMIN_API_KEY=." .env; then
  printf "\nADMIN_API_KEY=%s\n" "$(openssl rand -hex 32)" >>.env
fi
chmod 600 .env
mkdir -p backups
chmod 700 backups
sh deploy/certs.sh
sh deploy/check.sh
docker compose up --build -d

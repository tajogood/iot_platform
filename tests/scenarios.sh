#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
project="rules-$(openssl rand -hex 8)"
export DEMO_UID="$(id -u)" DEMO_GID="$(id -g)" DB_PASSWORD="$(openssl rand -hex 24)"
compose() { docker compose -p "$project" "$@"; }
trap 'compose down --volumes' EXIT
compose up -d --wait db
compose build server
compose run --rm --no-deps -e ENABLE_DEMO_EMAIL=no server python -m simulator.scenarios "${1:-all}"

#!/bin/sh
# Dedicated project, no shared database, no exposed ports.
set -eu
cd "$(dirname "$0")/.."
project="replay-$(openssl rand -hex 8)"
export DEMO_UID="$(id -u)" DEMO_GID="$(id -g)" DB_PASSWORD="$(openssl rand -hex 24)"
sh deploy/certs.sh
compose() { docker compose -p "$project" "$@"; }
trap 'compose down --volumes' EXIT
compose up -d --wait db broker
compose run --rm --no-deps --build -e REPLAY_TEST=1 \
    -v "$PWD/tests:/app/tests:ro" -v "$PWD/certs:/app/certs:ro" \
    server python -u -m tests.replay

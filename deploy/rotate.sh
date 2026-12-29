#!/bin/sh
# Single-gateway demo. Replace the entire trust domain, keeping the DB and SQLite volumes.
set -eu
cd "$(dirname "$0")/.."
umask 077
work=$(mktemp -d ./certs.rotate.XXXXXX)
mkdir "$work/deploy"
cp deploy/certs.sh deploy/check.sh deploy/mosquitto.conf "$work/deploy/"
(cd "$work"; sh deploy/certs.sh; sh deploy/check.sh)
if openssl verify -CAfile "$work/certs/ca.crt" certs/gw-01/gw-01.crt >/dev/null 2>&1; then
  echo 'Old gateway certificate still trusted' >&2
  exit 1
fi
docker compose stop gateway server broker
mv certs "$work/retired"
mv "$work/certs" certs
docker compose up -d --force-recreate broker server gateway
echo "Old certificates no longer trusted. Securely dispose of $work/retired after verification."

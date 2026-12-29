#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
for name in server broker gw-01; do
  dir="certs/$name"
  cmp certs/ca.crt "$dir/ca.crt"
  openssl verify -CAfile certs/ca.crt -verify_hostname "$name" "$dir/$name.crt"
  pub=$(openssl x509 -in "$dir/$name.crt" -noout -pubkey)
  [ "$pub" = "$(openssl pkey -in "$dir/$name.key" -pubout)" ] || exit 1
  if ! openssl x509 -in "$dir/$name.crt" -checkend 2592000 -noout; then
    echo "Renew demo certificates within 30 days" >&2
  fi
done
grep -qx 'allow_anonymous false' deploy/mosquitto.conf
grep -qx 'require_certificate true' deploy/mosquitto.conf
grep -qx 'use_identity_as_username true' deploy/mosquitto.conf
if [ -f .env ]; then
  grep -Eq '^ADMIN_API_KEY=.{32,}$' .env
  grep -Eq '^READ_API_KEYS=.{32,}$' .env
  grep -Eq '^DB_PASSWORD=.{16,}$' .env
fi

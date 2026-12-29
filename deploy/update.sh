#!/bin/sh
# Signed, gateway-only Docker image update. Install the trusted public key out of band.
set -eu
[ "$#" = 2 ] || { echo 'Usage: sh deploy/update.sh image.tar image.sig' >&2; exit 2; }
umask 077
staging=$(mktemp -d)
trap 'rm -f "$staging/image.tar"; rmdir "$staging"' EXIT
cp "$1" "$staging/image.tar"
openssl dgst -sha256 -verify /etc/iot-platform/release.pub -signature "$2" "$staging/image.tar"
cd "$(dirname "$0")/.."
old=$(docker compose ps -q gateway)
[ -n "$old" ]
tag=$(docker inspect --format '{{.Config.Image}}' "$old")
previous=$(docker inspect --format '{{.Image}}' "$old")
case "$tag" in ''|sha256:*|*@*) exit 2;; esac
apply() {
  docker image tag "$1" "$tag" &&
  docker compose up -d --no-deps --force-recreate --no-build --pull never gateway
}
# Publisher exports a single untagged image with docker save IMAGE_ID.
loaded=$(docker image load -i "$staging/image.tar")
id=$(printf '%s\n' "$loaded" | sed -n 's/^Loaded image ID: //p')
[ "$loaded" = "Loaded image ID: $id" ]
printf '%s\n' "$id" | grep -Eq '^sha256:[0-9a-f]{64}$'
docker image tag "$previous" "iot-gateway-rollback:local"
ready() {
  docker compose exec -T server python - "$since" <<'PY'
import sys
from server.ingest import connect
from transport import SITE, GATEWAY
with connect() as db:
    row=db.execute("""SELECT 1 FROM gateway_status WHERE site_id=%s AND gateway_id=%s
        AND received_at>to_timestamp(%s)
        AND EXISTS (SELECT 1 FROM config_feedback WHERE request_id='config'
          AND received_at>to_timestamp(%s) AND body->>'ok'='true'
          AND (body->>'revision')::bigint=(SELECT max(revision) FROM points))
        AND EXISTS (SELECT 1 FROM readings WHERE site_id=%s AND quality='good'
          AND received_at>to_timestamp(%s) AND received_at>now()-interval '10 seconds') LIMIT 1""",(SITE,GATEWAY,sys.argv[1],sys.argv[1],SITE,sys.argv[1])).fetchone()
    raise SystemExit(0 if row else 1)
PY
}
# Stop first so an earlier heartbeat cannot qualify a replacement.
docker compose stop gateway
since=$(docker compose exec -T db psql -XAt -U postgres -c 'SELECT extract(epoch FROM clock_timestamp())') || {
  docker compose start gateway
  exit 1
}
if apply "$id"; then
  for n in $(seq 1 40); do
    if [ "$(docker inspect --format '{{.Image}}' "$(docker compose ps -q gateway)")" = "$id" ] && ready; then echo "Gateway update verified"; exit 0; fi
    sleep 2
  done
fi
echo 'Update failed. Restoring previous gateway image.' >&2
apply "$previous"
exit 1

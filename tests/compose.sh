#!/bin/sh
# Disposable hosted runner only. No production secrets or existing installations.
set -eu
[ "${GITHUB_ACTIONS:-}" = true ] && [ "${RUNNER_ENVIRONMENT:-}" = github-hosted ] || exit 2
[ "$COMPOSE_PROJECT_NAME" = "acceptance-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT" ] || exit 2
umask 077
sql() {
  docker compose exec -T db psql -XAt -v ON_ERROR_STOP=1 -U postgres -d "${2:-postgres}" -c "$1"
}
ready() {
  for i in $(seq 1 60); do
    if python3 deploy/watch.py && [ "$(sql "SELECT count(distinct point_id) FROM readings WHERE quality='good' AND received_at>now()-interval '75 seconds'")" = 4 ] &&
      [ "$(sql "SELECT body->>'ok' FROM config_feedback WHERE request_id='config'")" = true ]; then
      return 0
    fi
    sleep 3
  done
  return 1
}
container() { docker compose ps -q gateway; }
image() { docker inspect --format '{{.Image}}' "$(container)"; }
case "$1" in
install)
  [ ! -e .env ] && [ ! -e certs ] || exit 2
  sh start.sh
  ready
  python3 - <<'PY'
from base64 import b64encode
from urllib.request import urlopen,Request
from urllib.error import HTTPError
from pathlib import Path
env=dict(line.split('=',1) for line in Path('.env').read_text().splitlines() if '=' in line)
url='http://127.0.0.1:8000/'
try:
    urlopen(url,timeout=10)
    raise AssertionError('Expected authentication challenge')
except HTTPError as exc:
    assert exc.code==401
token=b64encode(('bootstrap:'+env['ADMIN_API_KEY']).encode()).decode()
assert b'id="root"' in urlopen(Request(url,headers={'Authorization':'Basic '+token}),timeout=10).read()
PY
  ;;
restore)
  for i in $(seq 1 70); do
    if [ -e backups/.last-success ]; then break; fi
    sleep 5
  done
  test -e backups/.last-success
  sql "UPDATE rules SET trip=789 WHERE code='co2'"
  sample="SELECT point_id,ts,value,quality FROM readings WHERE quality='good' ORDER BY ts,point_id LIMIT 1"
  original=$(sql "$sample")
  test -n "$original"
  sleep 2
  docker compose run --rm --no-deps backup once
  file=$(ls -1 backups/iot-*.dump | sort | tail -1)
  docker compose run --rm --no-deps --entrypoint sh backup /ops/restore.sh "${file##*/}" trial_restore
  [ "$(sql "SELECT trip FROM rules WHERE code='co2'" trial_restore)" = 789 ]
  [ "$(sql 'SELECT count(distinct point_id) FROM readings' trial_restore)" = 4 ]
  [ "$(sql "$sample" trial_restore)" = "$original" ]
  [ "$(sql "$sample")" = "$original" ]
  [ "$(sql "SELECT trip FROM rules WHERE code='co2'")" = 789 ]
  ;;
replace)
  cp certs/gw-01/gw-01.crt "$RUNNER_TEMP/old.crt"
  docker compose stop gateway
  for i in $(seq 1 55); do
    if curl -sS --max-time 5 http://127.0.0.1:8000/healthz | grep -q collection; then break; fi
    sleep 3
  done
  [ "$(sql "SELECT count(*) FROM alerts WHERE code IN ('gateway','ops_collection') AND recovered_at IS NULL")" = 1 ]
  sh deploy/rotate.sh
  if openssl verify -CAfile certs/ca.crt "$RUNNER_TEMP/old.crt"; then exit 1; fi
  ready
  [ "$(sql "SELECT count(*) FROM alerts WHERE code IN ('gateway','ops_collection') AND recovered_at IS NOT NULL")" -ge 1 ]
  ;;
update)
  key="$RUNNER_TEMP/test.key"
  archive="$RUNNER_TEMP/gateway.tar"
  openssl genpkey -algorithm RSA -out "$key" -pkeyopt rsa_keygen_bits:2048
  openssl pkey -in "$key" -pubout -out "$RUNNER_TEMP/release.pub"
  sudo install -D -m 644 "$RUNNER_TEMP/release.pub" /etc/iot-platform/release.pub
  base=$(docker inspect --format '{{.Config.Image}}' "$(container)")
  for variant in healthy stopped; do
    printf 'FROM %s\nLABEL variant=%s\n' "$base" "$variant" >"$RUNNER_TEMP/Dockerfile"
    if [ "$variant" = stopped ]; then
      printf 'ENTRYPOINT ["sh","-c","sleep 600"]\n' >>"$RUNNER_TEMP/Dockerfile"
      printf 'CMD []\n' >>"$RUNNER_TEMP/Dockerfile"
    fi
    candidate=$(docker build --quiet --pull=false - < "$RUNNER_TEMP/Dockerfile")
    docker image save -o "$archive" "$candidate"
    openssl dgst -sha256 -sign "$key" -out "$archive.sig" "$archive"
    before=$(container)
    previous=$(image)
    if [ "$variant" = healthy ]; then
      printf invalid >"$archive.bad"
      if sh deploy/update.sh "$archive" "$archive.bad"; then exit 1; fi
      [ "$(container)" = "$before" ]
      sh deploy/update.sh "$archive" "$archive.sig"
      [ "$(image)" = "$candidate" ]
    else
      if sh deploy/update.sh "$archive" "$archive.sig"; then exit 1; fi
      [ "$(container)" != "$before" ]
      [ "$(image)" = "$previous" ]
    fi
    ready
  done
  ;;
*) exit 2;;
esac

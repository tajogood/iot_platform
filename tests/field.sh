#!/bin/sh
# Run from repository root, with a disposable PostgreSQL cluster and dependencies on PATH.
set -eu
[ "${FIELD_TEST:-}" = yes ]
umask 077
root=$(mktemp -d)
echo "Isolated logs in $root"
cp -R db deploy gateway server simulator transport.py contracts.py "$root/"
mkdir "$root/web"
cp -R web/dist "$root/web/"
cd "$root"
export PYTHONPATH="$PWD:${PYTHONPATH:-}" MQTT_HOST=localhost MODBUS_HOST=127.0.0.1
export CONSOLE_LOGIN=yes WAIT_FOR_CONFIG=yes ADMIN_API_KEY=$(openssl rand -hex 32)
export READ_API_KEYS=$(openssl rand -hex 32) GATEWAY_STATE=$root/first
export PGDATABASE="field_$(openssl rand -hex 4)"
createdb "$PGDATABASE"
export DATABASE_URL="postgresql://localhost:${PGPORT:-5432}/$PGDATABASE"
sed "s|/certs/|$root/certs/|g;s|/mosquitto/config/|$root/deploy/|" deploy/mosquitto.conf >test.conf
start_services() {
  mosquitto -c test.conf >>broker.log 2>&1 & broker=$!
  python -m uvicorn server.api:app >>api.log 2>&1 & api=$!
  mkdir "$GATEWAY_STATE"
  python -m gateway.collect >>gateway.log 2>&1 & gateway=$!
}
probe() {
  for n in $(seq 1 45); do
    if python deploy/watch.py >health.log 2>&1 && [ -f "$GATEWAY_STATE/active.json" ] &&
      python -c 'import json,os; assert json.load(open(os.environ["GATEWAY_STATE"]+"/active.json"))["sensors"]'; then return; fi
    sleep 1
  done
  cat health.log
  exit 1
}
sh deploy/certs.sh >cert.log 2>&1
sh deploy/check.sh
python -m simulator.meter >meter.log 2>&1 & meter=$!
python -m simulator.temperature >temperature.log 2>&1 & temperature=$!
trap 'kill $meter $temperature ${broker:-} ${gateway:-} ${api:-} 2>/dev/null || true' EXIT
start_services
probe
python - <<'PY'
import base64,os,json
from urllib.request import Request,urlopen
from urllib.error import HTTPError
url="http://127.0.0.1:8000/"
try:
    urlopen(url)
    raise AssertionError("anonymous access")
except HTTPError as err:
    assert err.code==401
auth=base64.b64encode(("bootstrap:"+os.environ["ADMIN_API_KEY"]).encode()).decode()
assert urlopen(Request(url,headers={"Authorization":"Basic "+auth})).status==200
spec=dict(point_id="mediaart.hall.env.co2",name="CO2",unit="ppm",source="modbus",address=12,interval_s=1)
headers={"X-Actor":"checker","X-Admin-Key":os.environ["ADMIN_API_KEY"],"Content-Type":"application/json"}
def post(path,body,method):
    return json.load(urlopen(Request(url+"api/v1/manage/sensors"+path,headers=headers,
                                   data=json.dumps(body).encode(),method=method)))
revision=post("",spec,"POST")["revision"]
post("/"+spec["point_id"],dict(state="testing",revision=revision,reason="test"),"PUT")
PY
sleep 6
kill "$gateway"
wait "$gateway" || :
gateway=''
for n in $(seq 1 55); do
  python deploy/watch.py >health.log 2>&1 || :
  if grep -q collection health.log; then break; fi
  sleep 1
done
grep collection health.log
[ "$(psql -XAtc "SELECT count(*) FROM alerts WHERE code IN ('gateway','ops_collection') AND recovered_at IS NULL")" = 1 ]
echo "Collection stopped and one alert recorded"
kill "$api" "$broker"
wait "$api" || :
wait "$broker" || :
api=''
broker=''
if python deploy/watch.py; then exit 1; fi
mv certs old
sh deploy/certs.sh >>cert.log 2>&1
sh deploy/check.sh
if openssl verify -CAfile certs/ca.crt old/gw-01.crt 2>/dev/null; then exit 1; fi
export GATEWAY_STATE=$root/replacement
start_services
probe
grep -q 'mediaart.hall.env.co2' replacement/active.json
sleep 6
python deploy/watch.py
[ "$(psql -XAtc "SELECT count(*) FROM readings WHERE point_id='mediaart.hall.env.co2' AND received_at>now()-interval '5 seconds'")" -gt 0 ]
[ "$(psql -XAtc "SELECT count(*) FROM alerts WHERE code IN ('gateway','ops_collection') AND recovered_at IS NOT NULL")" -gt 0 ]
echo 'Login, independent stop detection, trust rotation, fresh gateway config and recovery passed'

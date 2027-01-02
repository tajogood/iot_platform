import asyncio
import base64
import binascii
import csv
import hmac
import hashlib
import secrets
from typing import Literal
import io
import json
import os
import time
import uuid
from datetime import date, timedelta

from fastapi import Response, APIRouter, Body, Depends, Header, HTTPException, Request, Security
from fastapi.security import APIKeyHeader
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from pydantic import AwareDatetime, Field, ValidationError

from contracts import Sensor, Strict, BUILTINS, defaults
from server.ingest import connect
from server.rollups import replace_meter
from transport import CONFIG, ENERGY, SITE, CONTACT

admin_key=APIKeyHeader(name="X-Admin-Key",auto_error=False)


def admin(request:Request, key: str | None=Security(admin_key), actor: str=Header(default="",alias="X-Actor",max_length=100)):
    secret=os.getenv("ADMIN_API_KEY")
    if not key:
        # Browser credentials only for the sensor console, never for other API calls.
        route = request.scope["route"].path
        if (os.getenv("CONSOLE_LOGIN") != "yes"
                or request.headers.get("X-Sensor-Console") != "1"
                or request.headers.get("Sec-Fetch-Site") != "same-origin"
                or not (route == "/api/v1/manage/probe" or route == "/api/v1/manage/sensors"
                        or route.startswith("/api/v1/manage/sensors/")
                        or route == "/api/v1/manage/inventory" or route.startswith("/api/v1/manage/inventory/")
                        or route == "/api/v1/manage/gateways" or route.startswith("/api/v1/manage/gateways/"))):
            raise HTTPException(403,"인증 키가 필요합니다")
        try:
            scheme, token = request.headers.get("authorization", "").split()
            actor, key = base64.b64decode(token, validate=True).decode().split(":", 1)
            if scheme.lower() != "basic" or not key or not actor or actor != actor.strip():
                raise ValueError()
        except (ValueError, binascii.Error):
            raise HTTPException(403,"관리자 로그인이 필요합니다")
        if actor != "bootstrap":
            secret = None
    if not secret or not hmac.compare_digest(key.encode(),secret.encode()):
        with connect() as db:
            user=db.execute("SELECT * FROM console_users WHERE site_id=%s AND actor=%s AND enabled AND facilities IS NULL",
                            (SITE,actor.strip())).fetchone()
        route=request.scope["route"].path
        allowed={"admin","operator","viewer"} if route in (
            "/api/v1/manage/quality","/api/v1/manage/reports/{kind}") else {"admin"}
        if route in ("/api/v1/manage/alerts/{aid}/actions", "/api/v1/manage/advices/{day}/review"):
            allowed.add("operator")
        if user and user["role"] in allowed and hmac.compare_digest(
                user["digest"],hashlib.sha256(key.encode()).hexdigest()):
            return user["actor"]
        raise HTTPException(403,"관리자 키가 필요합니다")
    if not actor.strip():
        raise HTTPException(422,"작업자를 입력하세요")
    return actor.strip()


manage=APIRouter(prefix="/api/v1/manage",dependencies=[Depends(admin)])
views=APIRouter()


def get(db,pid,lock=False):
    row=db.execute("SELECT * FROM points WHERE site_id=%s AND point_id=%s"+
                   (" FOR UPDATE" if lock else ""),(SITE,pid)).fetchone()
    if not row:
        raise HTTPException(404,"포인트 없음")
    return row


def log(db,pid,actor,kind,detail):
    db.execute("INSERT INTO device_history(site_id,point_id,actor,kind,detail) VALUES (%s,%s,%s,%s,%s)",
               (SITE,pid,actor,kind,Jsonb(detail)))


def ua_catalog(db,gid):
    row=db.execute("""SELECT q.body->'remote'->'ua' AS catalog,
            g.enabled AND q.received_at>clock_timestamp()-interval '125 seconds' AS fresh
            FROM push_queue_status q JOIN push_gateways g USING (site_id,gateway_id)
            WHERE q.site_id=%s AND q.gateway_id=%s""",(SITE,gid)).fetchone()
    if not row or not row["fresh"]:
        return dict(state="stale",tags=[])
    return row["catalog"] or dict(state="unsupported",tags=[])


def record(db,spec,state,actor,reason,create=False):
    db.execute("SELECT pg_advisory_xact_lock(317001)")
    pid=spec.point_id
    if spec.edge and spec.edge.driver=="opcua":
        if db.execute("""SELECT 1 FROM points WHERE site_id=%s AND spec->>'gateway_id'=%s
                    AND spec->'edge'->>'ua_tag'=%s AND point_id<>%s""",
                    (SITE,spec.gateway_id,spec.edge.ua_tag,pid)).fetchone():
            raise HTTPException(409,"이미 연결된 OPC UA 태그입니다")
        if create or state=="testing":
            catalog=ua_catalog(db,spec.gateway_id)
            tag=next((t for t in catalog["tags"] if t["key"]==spec.edge.ua_tag),None)
            if catalog["state"]!="ready" or not tag:
                raise HTTPException(409,"최근 게이트웨이 보고에서 해당 태그를 찾을 수 없습니다")
            if (tag["kind"]=="Boolean")!=(spec.unit=="bool"):
                raise HTTPException(422,"불리언 태그와 센서 단위를 확인하세요")
    if spec.gateway_id=="_mqtt" and (create or state=="testing"):
        from server.external_mqtt import allowed
        if not allowed(spec.topic):
            raise HTTPException(422,"외부 MQTT 설정과 허용 토픽 접두어를 확인하세요")
    if spec.source == "push" and spec.gateway_id not in ("_direct","_mqtt") and not db.execute(
        "SELECT 1 FROM push_gateways WHERE site_id=%s AND gateway_id=%s",
        (SITE,spec.gateway_id)).fetchone():
        raise HTTPException(422,"등록된 게이트웨이를 선택하세요")
    if spec.edge and (create or state in ("testing","operating")):
        pair=db.execute("""SELECT main_id,spare_id FROM gateway_pairs
            WHERE site_id=%s AND %s IN (main_id,spare_id)""",(SITE,spec.gateway_id)).fetchone()
        if pair:
            if spec.gateway_id!=pair["main_id"] or spec.edge.driver!="modbus":
                raise HTTPException(409,"이중화 중에는 주 게이트웨이에 Modbus TCP 센서만 배정할 수 있습니다")
            if not db.execute("""SELECT count(*)=2 AS ready FROM push_queue_status
                    WHERE site_id=%s AND gateway_id=ANY(%s)
                    AND (body->'remote'->'ha_tcp') ? %s""",
                    (SITE,[pair["main_id"],pair["spare_id"]],spec.edge.link or "")).fetchone()["ready"]:
                raise HTTPException(409,"두 게이트웨이에 동일한 장비 ID를 먼저 설정하세요")
    if spec.edge and (spec.edge.data_type!="uint16" or spec.edge.byte_order!="big") and (create or state in ("testing","operating")):
        if not db.execute("""SELECT 1 FROM push_queue_status WHERE site_id=%s AND gateway_id=%s
                           AND body->'remote'->>'typed_modbus'='true'""",(SITE,spec.gateway_id)).fetchone():
            raise HTTPException(422,"게이트웨이 v1.6 이상으로 업데이트하고 상태 보고 후 다시 시도하세요")
    if spec.edge and spec.edge.link and (create or state in ("testing","operating")):
        status=db.execute("""SELECT body->'remote'->'links' AS links FROM push_queue_status
                            WHERE site_id=%s AND gateway_id=%s""",(SITE,spec.gateway_id)).fetchone()
        if not status or (status["links"] or {}).get(spec.edge.link)!=spec.edge.driver:
            raise HTTPException(422,"게이트웨이의 최근 보고에서 해당 통신 방식과 장비 ID를 확인할 수 없습니다.")
    for component in spec.components:
        if get(db,component)["spec"]["unit"]!="kW":
            raise HTTPException(422,"전력 포인트만 합산할 수 있습니다")
    data=Jsonb(spec.model_dump(mode="json"))
    rev=db.execute("INSERT INTO point_configs(site_id,point_id,spec,state,actor,reason) "
                   "VALUES (%s,%s,%s,%s,%s,%s) RETURNING revision",
                   (SITE,pid,data,state,actor,reason)).fetchone()["revision"]
    try:
        query="INSERT INTO points(site_id,point_id,name,source,address,revision,spec,state) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)"
        if not create:
            query+=""" ON CONFLICT(site_id,point_id) DO UPDATE SET name=excluded.name,
                      source=excluded.source,address=excluded.address,revision=excluded.revision,
                      spec=excluded.spec,state=excluded.state"""
        db.execute(query,(SITE,pid,spec.name,spec.source,spec.address,rev,data,state))
    except UniqueViolation:
        raise HTTPException(409,"포인트 ID, 이름 또는 통신 주소 중복")
    from server.tenants import check_limit
    owner=db.execute("SELECT customer_id FROM tenant_points WHERE site_id=%s AND point_id=%s",(SITE,pid)).fetchone()
    if owner:
        check_limit(db,owner["customer_id"])
    # Never carry a pending timer across tests, maintenance, or a remapped sensor.
    db.execute("DELETE FROM rule_progress WHERE site_id=%s AND target=%s",(SITE,pid))
    log(db,pid,actor,reason,{"revision":rev,"state":state})
    return {"revision":rev,"point_id":pid,"state":state}


def seed(db):
    for s in defaults():
        if not db.execute("SELECT 1 FROM points WHERE site_id=%s AND point_id=%s",
                          (SITE,s.point_id)).fetchone():
            record(db,s,"operating","system","기존 모의 포인트",True)


def snapshot():
    with connect() as db:
        rows=db.execute("SELECT revision,spec,state FROM points WHERE site_id=%s AND source!='push' ORDER BY point_id",
                        (SITE,)).fetchall()
    return dict(revision=max(r["revision"] for r in rows),
                sensors=[r["spec"] for r in rows if r["state"] in ("testing","operating","maintenance")])


async def distribute(client):
    import logging
    last=0
    due=0
    while True:
        try:
            if client.is_connected():
                body=await asyncio.to_thread(snapshot)
                if last!=body["revision"] or time.monotonic()>=due:
                    if client.publish(CONFIG,json.dumps(body),qos=1,retain=True).rc==0:
                        last=body["revision"]
                        due=time.monotonic()+60
            else:
                last=0
        except Exception:
            logging.exception("설정 배포 재시도")
        await asyncio.sleep(1)


def issue_sensor_key(db,pid,response):
    token=secrets.token_urlsafe(32)
    db.execute("""INSERT INTO sensor_push_keys(site_id,point_id,digest) VALUES(%s,%s,%s)
        ON CONFLICT(site_id,point_id) DO UPDATE SET digest=excluded.digest""",
        (SITE,pid,hashlib.sha256(token.encode()).hexdigest()))
    response.headers["Cache-Control"]="no-store"
    return token


@manage.post("/sensors")
def create(spec:Sensor,response:Response,actor=Depends(admin)):
    with connect() as db:
        result=record(db,spec,"testing" if spec.edge else "registered",actor,"등록",True)
        if spec.gateway_id=="_direct":
            result["token"]=issue_sensor_key(db,spec.point_id,response)
        return result


@manage.post("/sensors/{pid}/rotate-key")
def rotate_sensor_key(pid:str,response:Response,actor=Depends(admin)):
    with connect() as db:
        row=get(db,pid,True)
        if row["spec"].get("gateway_id")!="_direct":
            raise HTTPException(422,"직접 수신 센서만 키를 발급할 수 있습니다")
        log(db,pid,actor,"센서 키 재발급",{})
        return {"token":issue_sensor_key(db,pid,response)}


@manage.post("/csv")
def bulk(content:str=Body(media_type="text/csv"),dry_run:bool=True,actor=Depends(admin)):
    rows=csv.DictReader(io.StringIO(content.lstrip("\ufeff")),strict=True)
    accepted=[]
    errors=[]
    with connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(317001)")  # Outer transaction for all row savepoints.
        try:
            for raw in rows:
                try:
                    with db.transaction():
                        spec=Sensor.model_validate({k:v for k,v in raw.items() if v!=""})
                        accepted.append(record(db,spec,"registered",actor,"CSV 등록",True))
                except (ValidationError,HTTPException) as e:
                    errors.append(dict(line=rows.line_num,reason=str(e)[:400]))
        except csv.Error as e:
            errors.append(dict(line=rows.line_num,reason=str(e)))
        if not accepted and not errors:
            errors.append(dict(line=1,reason="자료 없음"))
        if errors or dry_run:
            db.rollback()
    return dict(committed=not errors and not dry_run,valid=len(accepted),errors=errors)


@manage.put("/templates/{model}")
def template(model:str,spec:Sensor,actor=Depends(admin)):
    data=spec.model_dump(mode="json",include={"source","address","scale","unit","interval_s","low","high"})
    with connect() as db:
        db.execute("INSERT INTO templates VALUES(%s,%s,%s,%s) ON CONFLICT(site_id,model) "
                   "DO UPDATE SET spec=excluded.spec,actor=excluded.actor",(SITE,model,Jsonb(data),actor))
    return data


@manage.get("/templates")
def templates():
    with connect() as db:
        return db.execute("SELECT model,spec FROM templates WHERE site_id=%s",(SITE,)).fetchall()


def ask(request,data):
    mid=str(uuid.uuid4())
    payload=dict(request_id=mid,expires=time.time()+10,**data)
    if request.app.state.mqtt.publish(CONFIG,json.dumps(payload),qos=1).rc:
        raise HTTPException(503,"게이트웨이 연결 확인 필요")
    with connect() as db:
        db.autocommit=True
        for _ in range(60):
            result=db.execute("SELECT body FROM config_feedback WHERE request_id=%s",(mid,)).fetchone()
            if result:
                return result["body"]
            time.sleep(.1)
    raise HTTPException(504,"시험 응답 시간 초과")


@manage.post("/probe")
def probe(spec:Sensor,request:Request):
    if spec.source=="push":
        raise HTTPException(422,"PUSH 센서는 송신 장비에서 전송하세요")
    return ask(request,{"probe":spec.model_dump(mode="json")})


@manage.post("/discover")
def discover(request:Request):
    return ask(request,{"discover":True})


@manage.get("/sensors")
def listing():
    with connect() as db:
        rows=db.execute("SELECT p.*,c.maintenance_until,last_reading.value,last_reading.received_at             FROM points p JOIN point_configs c USING(revision)             LEFT JOIN LATERAL (SELECT value,received_at FROM readings                 WHERE site_id=p.site_id AND point_id=p.point_id ORDER BY ts DESC LIMIT 1)             last_reading ON true WHERE p.site_id=%s ORDER BY point_id",(SITE,)).fetchall()
        limits={entry["point_id"]:entry for entry in db.execute(
            "SELECT point_id,revision,config,updated_at FROM sensor_thresholds WHERE site_id=%s",(SITE,))}
        ack=db.execute("SELECT body,received_at FROM config_feedback WHERE request_id='config'").fetchone()
        for r in rows:
            r["thresholds"]=limits.get(r["point_id"])
            r["due"]=[k for k in ("next_calibration","next_battery","warranty_until")
                      if r["spec"].get(k) and date.fromisoformat(r["spec"][k])<=date.today()+timedelta(days=30)]
        revision=max(r["revision"] for r in rows if r["source"]!="push")
        result="pending"
        if ack:
            if not ack["body"]["ok"]:
                result="failed"
            elif ack["body"]["revision"]==revision:
                result="applied"
        gateways=db.execute("""SELECT g.gateway_id,g.name,g.enabled,q.body->'remote'->'links' AS links,
            q.received_at AS links_reported FROM push_gateways g LEFT JOIN push_queue_status q
            USING(site_id,gateway_id) WHERE g.site_id=%s ORDER BY g.name""",(SITE,)).fetchall()
        from server.external_mqtt import subscriber
        return dict(points=rows,mqtt=subscriber.describe(),gateways=gateways,feedback=ack,revision=revision,application=result)


@manage.get("/sensors/{pid}/history")
def history(pid:str):
    with connect() as db:
        get(db,pid)
        return {table:db.execute(f"SELECT * FROM {table} WHERE site_id=%s AND point_id=%s ORDER BY 1 DESC",
                                  (SITE,pid)).fetchall()
                for table in ("point_configs","device_history","corrections")}


class Change(Strict):
    revision:int
    reason:str=Field(min_length=1)
    state:str|None=None
    spec:Sensor|None=None
    restore:int|None=None
    until:AwareDatetime|None=None
    field_value:float|None=None
    screen_value:float|None=None
    verified:bool=False
    confirm_safety:bool=False


@manage.put("/sensors/{pid}")
def change(pid:str,change:Change,actor=Depends(admin)):
    with connect() as db:
        current=get(db,pid,True)
        if change.revision!=current["revision"]:
            raise HTTPException(409,"최신 설정을 다시 조회하세요")
        prev=current["state"]
        state=change.state or prev
        paths={"registered":["testing","disabled"],"testing":["operating","disabled"],
               "operating":["maintenance","disabled","testing"],
               "maintenance":["testing","operating","disabled"],"disabled":["testing"]}
        if state!=prev and state not in paths[prev]:
            raise HTTPException(422,"허용되지 않은 상태 전환")
        if current["source"]=="contact" and state!=prev and state!="operating" and not change.confirm_safety:
            raise HTTPException(422,"안전 신호 중지 재확인 필요")
        spec=change.spec or Sensor.model_validate(current["spec"])
        if change.restore is not None:
            old=db.execute("SELECT spec FROM point_configs WHERE site_id=%s AND point_id=%s AND revision=%s",
                           (SITE,pid,change.restore)).fetchone()
            if not old:
                raise HTTPException(404,"설정 버전 없음")
            spec=Sensor.model_validate(old["spec"])
        if spec.point_id!=pid or spec.unit!=current["spec"]["unit"] or spec.serial!=current["spec"]["serial"]:
            raise HTTPException(422,"포인트 ID와 단위는 유지하고 기기 번호는 교체 API를 사용하세요")
        if spec.gateway_id != current["spec"].get("gateway_id","gw-01"):
            raise HTTPException(422,"게이트웨이 변경 시 새 센서를 등록하세요")
        mapping=("source","address","scale","conversion","value_path","topic")
        edge_changed=spec.edge!=Sensor.model_validate(current["spec"]).edge
        if (edge_changed or any(spec.model_dump()[k]!=current["spec"].get(k) for k in mapping)) and state not in ("registered","testing"):
            raise HTTPException(422,"통신 설정 변경 시 시험 상태가 필요합니다")
        if state=="operating" and prev!=state:
            if not change.verified or change.field_value is None or change.screen_value is None:
                raise HTTPException(422,"현장값과 화면값 대조 확인 필요")
            log(db,pid,actor,"시운전 확인",change.model_dump(mode="json",exclude={"spec"}))
        if prev=="maintenance":
            raise HTTPException(409,"점검 종료 후 설정을 변경하세요")
        if state=="maintenance":
            now=db.execute("SELECT clock_timestamp() t").fetchone()["t"]
            if not change.until or not now<change.until<=now+timedelta(days=31):
                raise HTTPException(422,"31일 이내 점검 종료 시각을 지정하세요")
        result=record(db,spec,state,actor,change.reason)
        if state=="maintenance":
            db.execute("UPDATE point_configs SET maintenance_until=%s WHERE revision=%s",
                       (change.until,result["revision"]))
        return result


def resume_due(db,now):
    rows=db.execute("""SELECT p.* FROM points p JOIN point_configs c USING(revision)
        WHERE p.site_id=%s AND p.state='maintenance' AND c.maintenance_until<=%s
        ORDER BY p.point_id FOR UPDATE OF p SKIP LOCKED""",(SITE,now)).fetchall()
    for row in rows:
        record(db,Sensor.model_validate(row["spec"]),"operating","system","점검 기간 만료")


@manage.post("/sensors/{pid}/resume")
def resume(pid:str,revision:int,actor=Depends(admin)):
    with connect() as db:
        row=get(db,pid,True)
        if row["state"]!="maintenance" or row["revision"]!=revision:
            raise HTTPException(409,"점검 상태를 다시 조회하세요")
        return record(db,Sensor.model_validate(row["spec"]),"operating",actor,"점검 조기 종료")


class Replacement(Strict):
    revision:int
    old_serial:str
    new_serial:str=Field(min_length=1)
    last_value:float|None=None
    first_value:float|None=None
    confirm_safety:bool=False


@manage.post("/sensors/{pid}/replace")
def replace(pid:str,item:Replacement,actor=Depends(admin)):
    with connect() as db:
        cur=get(db,pid,True)
        if cur["state"]=="maintenance":
            raise HTTPException(409,"점검 종료 후 교체하세요")
        s=Sensor.model_validate(cur["spec"])
        if cur["revision"]!=item.revision or s.serial!=item.old_serial or item.new_serial==s.serial:
            raise HTTPException(409,"기기 번호 또는 버전 불일치")
        if s.source=="contact" and not item.confirm_safety:
            raise HTTPException(422,"안전 신호 중지 재확인 필요")
        ts=db.execute("SELECT clock_timestamp() t").fetchone()["t"]
        if pid==ENERGY:
            if item.last_value is None or item.first_value is None:
                raise HTTPException(422,"교체 전후 누적값 필요")
            replace_meter(db,ts,item.old_serial,item.new_serial,item.last_value,item.first_value)
        s.serial=item.new_serial
        log(db,pid,actor,"기기 교체",dict(**item.model_dump(),ts=ts.isoformat()))
        return record(db,s,"testing",actor,"교체 후 시험")


class Account(Strict):
    username:str=Field(pattern=r"^[a-zA-Z0-9_.-]{1,50}$")
    role:Literal["viewer","operator","admin"]


@manage.get("/accounts")
def accounts():
    with connect() as db:
        return db.execute("SELECT actor,role FROM console_users WHERE site_id=%s ORDER BY actor",
                          (SITE,)).fetchall()


@manage.post("/accounts")
def issue(account:Account,actor=Depends(admin)):
    key=secrets.token_urlsafe(32)
    if account.username in ("system","bootstrap"):
        raise HTTPException(422,"예약된 사용자 이름입니다")
    with connect() as db:
        result=db.execute("""INSERT INTO console_users(site_id,actor,role,digest) VALUES(%s,%s,%s,%s)
            ON CONFLICT DO NOTHING RETURNING actor""",
            (SITE,account.username,account.role,hashlib.sha256(key.encode()).hexdigest())).fetchone()
        if not result:
            raise HTTPException(409,"이미 등록된 사용자입니다")
        log(db,"*",actor,"사용자 등록",account.model_dump())
    return {"key":key}


@manage.delete("/accounts/{username}")
def revoke(username:str,actor=Depends(admin)):
    with connect() as db:
        db.execute("DELETE FROM console_users WHERE site_id=%s AND actor=%s",(SITE,username))
        log(db,"*",actor,"사용자 키 폐기",{"username":username})
    return {"revoked":True}

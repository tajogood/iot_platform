"""HTTP gateway management and device-authenticated ingestion."""
from datetime import datetime, timezone, timedelta
import hashlib
import hmac
import secrets
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from pydantic import Field, AwareDatetime

from contracts import Strict, Sensor
from server.ingest import Reading, connect, store_message
from server.remote import Health, exchange
from server import ha
from server.registry import admin, log, manage, record, ua_catalog
from transport import GATEWAY, SITE

inbound = APIRouter(prefix="/api/v1/gateways")


class Profile(Strict):
    name: str = Field(min_length=1, max_length=80)
    location: str = Field(max_length=120, default="")
    timeout_s: int = Field(ge=30, le=86400, default=180)


class NewGateway(Profile):
    gateway_id: str = Field(pattern=r"^[a-z][a-z0-9_-]{1,47}$")


class Update(Profile):
    revision: int
    action: Literal["edit", "rotate", "pause", "resume"]


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


class QueueReport(Strict):
    remote: Health | None = None
    pending: int = Field(ge=0)
    retrying: int = Field(ge=0)
    held: int = Field(ge=0)
    recovered: int = Field(ge=0)
    oldest_s: int = Field(ge=0)
    last_ack: AwareDatetime | None


@manage.get("/gateways")
def listing():
    with connect() as db:
        last = db.execute("""SELECT max(received_at) AS ts FROM gateway_status
                             WHERE site_id=%s AND gateway_id=%s""", (SITE,GATEWAY)).fetchone()
        rows = [dict(gateway_id=GATEWAY,name="기본 게이트웨이",location="모의 장비",
                     timeout_s=125,last_seen=last["ts"],enabled=True,protocol="MQTT")]
        rows.extend(db.execute("""SELECT gateway_id,name,location,timeout_s,enabled,
            last_seen,revision,'HTTP PUSH' AS protocol FROM push_gateways
            WHERE site_id=%s ORDER BY gateway_id""",(SITE,)).fetchall())
        reports = db.execute("""SELECT gateway_id,body,received_at FROM push_queue_status
            WHERE site_id=%s UNION ALL
            (SELECT gateway_id,body,received_at FROM gateway_status
             WHERE site_id=%s AND gateway_id=%s ORDER BY received_at DESC LIMIT 1)""",
            (SITE,SITE,GATEWAY)).fetchall()
        by_id = {r["gateway_id"]:r for r in rows}
        for report in reports:
            body=report["body"]
            if "pending" in body and report["gateway_id"] in by_id:
                by_id[report["gateway_id"]]["queue"]={
                    **{k:body[k] for k in QueueReport.model_fields if k in body and k!="remote"},
                    "watches":(body.get("remote") or {}).get("watches"),
                    "fast_count":(body.get("remote") or {}).get("fast_count",0),
                    "reported_at":report["received_at"],
                    "stale":datetime.now(timezone.utc)-report["received_at"]>timedelta(seconds=125)}
        for row in rows:
            row["points"] = []
            row["status"] = ("중지" if not row["enabled"] else "수신 대기" if not row["last_seen"]
                             else "지연" if datetime.now(timezone.utc)-row["last_seen"] >
                             timedelta(seconds=row["timeout_s"]) else "연결됨")
        for p in db.execute("""SELECT p.name,p.point_id,p.spec->>'unit' AS unit,
                p.spec->>'gateway_id' AS gid,CASE WHEN p.source='contact' THEN 60 ELSE (p.spec->>'interval_s')::int END AS period,p.state,r.ts,r.value,r.quality
                FROM points p LEFT JOIN LATERAL
                (SELECT ts,value,quality FROM readings WHERE site_id=p.site_id AND point_id=p.point_id
                 ORDER BY ts DESC LIMIT 1) r ON true WHERE p.site_id=%s
                AND coalesce(p.spec->>'gateway_id','gw-01') NOT IN ('_direct','_mqtt') ORDER BY p.name""",(SITE,)):
            by_id[p.pop("gid") or GATEWAY]["points"].append(p)
        return rows


@manage.post("/gateways")
def create(item: NewGateway, response: Response, actor=Depends(admin)):
    gid = item.gateway_id
    if gid == GATEWAY:
        raise HTTPException(409,"기본 장비 ID는 사용할 수 없습니다")
    token = secrets.token_urlsafe(32)
    try:
        with connect() as db:
            db.execute("""INSERT INTO push_gateways
                (site_id,gateway_id,name,location,timeout_s,token_digest) VALUES(%s,%s,%s,%s,%s,%s)""",
                (SITE,gid,item.name,item.location,item.timeout_s,digest(token)))
            log(db,"gateway:"+gid,actor,"등록",item.model_dump())
    except UniqueViolation:
        raise HTTPException(409,"게이트웨이 ID 또는 이름이 중복됩니다")
    response.headers["Cache-Control"] = "no-store"
    return {"token":token}


@manage.put("/gateways/{gid}")
def update(gid:str, item:Update, response: Response, actor=Depends(admin)):
    token = secrets.token_urlsafe(32) if item.action=="rotate" else None
    try:
        with connect() as db:
            row = db.execute("""UPDATE push_gateways SET name=%s,location=%s,timeout_s=%s,
                token_digest=coalesce(%s,token_digest),enabled=coalesce(%s,enabled),
                last_seen=CASE WHEN %s THEN NULL ELSE last_seen END, revision=revision+1
                WHERE site_id=%s AND gateway_id=%s AND revision=%s RETURNING revision""",
                (item.name,item.location,item.timeout_s,digest(token) if token else None,
                 {"pause":False,"resume":True}.get(item.action),item.action in ("resume","rotate"),
                 SITE,gid,item.revision)).fetchone()
            if not row:
                raise HTTPException(409,"게이트웨이 목록을 새로고침하세요")
            if item.action in ("pause","rotate","resume"):
                from server.controls import reset_outputs
                reset_outputs(db,gid)
                db.execute("""UPDATE agent_jobs SET status='cancelled',finished=clock_timestamp()
                    WHERE site_id=%s AND gateway_id=%s AND status='pending' AND expires>clock_timestamp()""",(SITE,gid))
                db.execute("DELETE FROM push_queue_status WHERE site_id=%s AND gateway_id=%s",(SITE,gid))
            log(db,"gateway:"+gid,actor,item.action,item.model_dump())
    except UniqueViolation:
        raise HTTPException(409,"이미 사용 중인 이름입니다")
    response.headers["Cache-Control"] = "no-store"
    return {"token":token}


class PushReading(Reading):
    ts: AwareDatetime = Field(strict=False)


class Batch(Strict):
    generation: UUID | None = None
    message_id: UUID
    readings: list[PushReading] = Field(min_length=1,max_length=100)
    gateway_id: str = ""


def authenticate(db,gid,key):
    row = db.execute("""SELECT token_digest,enabled FROM push_gateways
        WHERE site_id=%s AND gateway_id=%s FOR UPDATE""",(SITE,gid)).fetchone()
    if not row or not key or not hmac.compare_digest(row["token_digest"],digest(key)):
        raise HTTPException(401,"장비 키를 확인하세요")
    if not row["enabled"]:
        raise HTTPException(403,"수신 중지 상태입니다")
    db.execute("UPDATE push_gateways SET last_seen=clock_timestamp() WHERE site_id=%s AND gateway_id=%s",
               (SITE,gid))


@inbound.post("/{gid}/heartbeat")
def heartbeat(gid:str, x_gateway_key:str=Header(default=""), report:QueueReport|None=None):
    with connect() as db:
        authenticate(db,gid,x_gateway_key)
        if report:
            if report.retrying+report.held>report.pending:
                raise HTTPException(422,"대기 건수 불일치")
            db.execute("""INSERT INTO push_queue_status(site_id,gateway_id,body)
                VALUES(%s,%s,%s) ON CONFLICT(site_id,gateway_id) DO UPDATE
                SET body=excluded.body,received_at=clock_timestamp()""",
                (SITE,gid,Jsonb(report.model_dump(mode="json",exclude={"remote":{"probe_result","link_result"}}))))
            if report.remote:
                result={"ok":True,"replay":True,"agent_task":exchange(db,gid,report.remote)}
                lease=ha.grant(db,gid,report.remote)
                if lease is not None:
                    result.update(lease)
                elif report.remote.integrated:
                    result["inputs"]=db.execute("""SELECT point_id, spec->'edge' AS edge,revision,
                        state='operating' AS operating,spec->>'unit' AS unit,
                        (spec->>'interval_s')::integer AS seconds FROM points
                        WHERE site_id=%s AND source='push' AND spec->>'gateway_id'=%s
                        AND jsonb_typeof(spec->'edge')='object' AND state IN ('testing','operating')
                        AND (coalesce(spec->'edge'->>'link','')='' OR %s)
                        AND (spec->'edge'->>'driver'!='rtu' OR %s)
                        AND (spec->'edge'->>'driver'!='opcua' OR %s)
                        AND (%s OR (coalesce(spec->'edge'->>'data_type','uint16')='uint16'
                             AND coalesce(spec->'edge'->>'byte_order','big')='big'))
                        ORDER BY point_id""",(SITE,gid,report.remote.links is not None,report.remote.rtu,report.remote.ua is not None,report.remote.typed_modbus)).fetchall()
                return result
    return {"ok":True}


@inbound.post("/{gid}/readings")
def ingest(gid:str,batch:Batch,x_gateway_key:str=Header(default="")):
    if batch.gateway_id and batch.gateway_id!=gid:
        raise HTTPException(422,"게이트웨이 ID 불일치")
    batch.gateway_id=gid
    with connect() as db:
        authenticate(db,gid,x_gateway_key)
        mid=store_batch(db,gid,batch)
    return {"message_id":mid}


def store_batch(db,gid,batch):
    logical,leased,needs_confirmation=ha.source(db,gid,batch.generation)
    ids = {r.point_id for r in batch.readings}
    allowed = db.execute("""SELECT point_id,spec->'edge'->>'driver' AS driver FROM points WHERE site_id=%s AND source='push'
        AND spec->>'gateway_id'=%s AND state IN ('testing','operating','maintenance')
        AND point_id=ANY(%s) ORDER BY point_id FOR SHARE""",(SITE,logical,list(ids))).fetchall()
    if leased is True and any(r["driver"]!="modbus" for r in allowed):
        raise HTTPException(409,"이중화는 Modbus TCP 센서만 지원합니다")
    if leased is False and any(r["driver"] for r in allowed):
        raise HTTPException(409,"현재 수집 권한이 필요합니다")
    if len(allowed)!=len(ids):
        from server.discovery import observe_gateway
        known = db.execute("SELECT point_id FROM points WHERE site_id=%s AND point_id=ANY(%s)",
                           (SITE,list(ids))).fetchall()
        observe_gateway(gid,batch.readings,ids-{r["point_id"] for r in known})
        raise HTTPException(403,"연결 센서와 시험 또는 운영 상태를 확인하세요")
    now=datetime.now(timezone.utc)
    if any(not now-timedelta(days=7)<=r.ts<=now+timedelta(seconds=5) for r in batch.readings):
        raise HTTPException(422,"측정 시각 범위 오류")
    try:
        mid=store_message(db,batch,batch.model_dump_json(exclude={"generation"} if batch.generation is None else set()).encode())
        if needs_confirmation:
            ha.confirm_sample(db,logical,batch)
    except ValueError as exc:
        raise HTTPException(409,str(exc))
    return mid


class Replay(Strict):
    messages: list[Batch] = Field(min_length=2,max_length=20)


@inbound.post("/{gid}/replay")
def replay(gid:str,body:Replay,x_gateway_key:str=Header(default="")):
    if (any(len(b.readings)!=1 or b.generation or b.gateway_id!=gid for b in body.messages)
            or len({b.message_id for b in body.messages})!=len(body.messages)):
        raise HTTPException(422,"일반 단일 측정 메시지만 묶을 수 있습니다")
    results={}
    with connect() as db:
        authenticate(db,gid,x_gateway_key)
        for batch in body.messages:
            try:
                with db.transaction():
                    store_batch(db,gid,batch)
                status=200
            except HTTPException as exc:
                status=exc.status_code
            results[str(batch.message_id)]=status
    return {"results":results}


@inbound.post("/{gid}/release")
def download_release(gid:str, job:UUID, x_gateway_key:str=Header(default="")):
    import base64
    from server.releases import available, release
    from server.remote import snapshot
    with connect() as db:
        authenticate(db,gid,x_gateway_key)
        row=snapshot(db,gid)
        if not row or not row["health"]:
            raise HTTPException(409,"장비 보고 필요")
        health=Health.model_validate(row["health"])
        target=available(health)
        if not target or not db.execute("""SELECT 1 FROM agent_jobs WHERE site_id=%s AND gateway_id=%s
            AND id=%s AND boot=%s AND action='update' AND status='pending' AND target=%s
            AND expires>clock_timestamp()""",(SITE,gid,job,health.boot,target)).fetchone():
            raise HTTPException(409,"유효한 업데이트 요청 없음")
        path=release(health.system)
        return dict(data=base64.b64encode(path.read_bytes()).decode(),signature=path.with_suffix(".sig").read_text().strip())


class UaBatch(Strict):
    sensors: list[Sensor] = Field(min_length=1,max_length=100)


@manage.get("/gateways/{gid}/opcua")
def opcua_tags(gid:str,actor=Depends(admin)):
    with connect() as db:
        catalog=ua_catalog(db,gid)
        linked=db.execute("""SELECT point_id,spec->'edge'->>'ua_tag' AS key FROM points
            WHERE site_id=%s AND spec->>'gateway_id'=%s AND spec->'edge'->>'driver'='opcua'""",
            (SITE,gid)).fetchall()
        return dict(**catalog,linked={r["key"]:r["point_id"] for r in linked})


@manage.post("/gateways/{gid}/opcua")
def opcua_register(gid:str,batch:UaBatch,actor=Depends(admin)):
    with connect() as db:
        result=[]
        for spec in batch.sensors:
            if spec.gateway_id!=gid or not spec.edge or spec.edge.driver!="opcua":
                raise HTTPException(422,"게이트웨이와 OPC UA 태그를 확인하세요")
            result.append(record(db,spec,"testing",actor,"OPC UA 태그 등록",True))
        return result


class Commission(Strict):
    boot: UUID
    sensor: Sensor


def reported_links(db,gid):
    row=db.execute("""SELECT g.enabled,q.body->'remote' AS health,q.received_at,
            q.received_at > clock_timestamp()-interval '125 seconds' AS fresh
        FROM push_gateways g LEFT JOIN push_queue_status q USING(site_id,gateway_id)
        WHERE g.site_id=%s AND g.gateway_id=%s""",(SITE,gid)).fetchone()
    if not row:
        raise HTTPException(404,"게이트웨이를 찾을 수 없습니다")
    health=row["health"] or {}
    if not row["enabled"] or not row["fresh"] or not health.get("integrated"):
        raise HTTPException(409,"통합 게이트웨이의 최근 125초 이내 상태 보고가 필요합니다")
    return dict(boot=health["boot"],reported=row["received_at"],links=health.get("links") or {},
                typed=health.get("typed_modbus",False))


def linked_points(db,gid):
    return db.execute("""SELECT p.point_id,p.name,p.state,p.spec->'edge' AS edge,
                p.spec->>'unit' AS unit,r.ts,r.quality,r.value,
                r.ts>=clock_timestamp()-greatest(15,3*(p.spec->>'interval_s')::int)*interval '1 second' AS recent
            FROM points p LEFT JOIN LATERAL (
                SELECT ts,quality,value FROM readings WHERE site_id=p.site_id AND point_id=p.point_id
                ORDER BY ts DESC LIMIT 1) r ON true
            WHERE p.site_id=%s AND p.spec->>'gateway_id'=%s AND p.spec->'edge'->>'link'<>''
            ORDER BY r.ts DESC NULLS LAST,p.point_id""",(SITE,gid)).fetchall()


@manage.get("/gateways/{gid}/commission")
def commissioning(gid:str):
    with connect() as db:
        return dict(**reported_links(db,gid),points=linked_points(db,gid))


def address_range(edge):
    from gateway.registers import width
    channel=edge["channel"]
    count=1 if edge["driver"]=="bacnet" else width(edge.get("data_type","uint16"),edge.get("byte_order","big"),channel)
    return range(channel,channel+count)


@manage.post("/gateways/{gid}/commission")
def commission(gid:str,item:Commission,actor=Depends(admin)):
    spec=item.sensor
    edge=spec.edge
    if not edge or not edge.link or spec.gateway_id!=gid or edge.driver not in ("modbus","rtu","bacnet"):
        raise HTTPException(422,"현장 장비를 선택하세요")
    with connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(317001)")
        db.execute("SELECT gateway_id FROM push_gateways WHERE site_id=%s AND gateway_id=%s FOR UPDATE",(SITE,gid))
        current=reported_links(db,gid)
        if current["boot"]!=str(item.boot) or current["links"].get(edge.link)!=edge.driver:
            raise HTTPException(409,"장비 설정이 변경되었습니다. 장비를 다시 탐색하세요")
        wanted=address_range(edge.model_dump())
        for point in linked_points(db,gid):
            old=point["edge"]
            if old["link"]!=edge.link or old["driver"]!=edge.driver:
                continue
            if edge.driver!="bacnet" and (edge.device,edge.function)!=(old.get("device",1),old.get("function",4)):
                continue
            if set(wanted).intersection(address_range(old)):
                raise HTTPException(409,"이미 배정된 주소입니다 · "+point["point_id"])
        return record(db,spec,"testing",actor,"장비 탐색 마법사에서 시험 등록",True)


@manage.get("/gateways/{gid}/incidents")
def incident_history(gid:str,days:int=7):
    """Count incidents opened in the window. Keep older active incidents visible."""
    if days not in (1,7,30):
        raise HTTPException(422,"조회 기간은 1일, 7일, 30일 중 선택하세요")
    now=datetime.now(timezone.utc)
    start=now-timedelta(days=days)
    with connect() as db:
        rows=db.execute("""WITH incidents AS (
                SELECT id,code,opened_at,recovered_at,stage,
                    CASE WHEN recovered_at IS NULL THEN 'open'
                         ELSE coalesce(detail->'resolution'->>'kind','unknown') END AS outcome,
                    detail->'resolution'->>'reason' AS reason,
                    greatest(0,extract(epoch FROM coalesce(recovered_at,%s)-opened_at))::bigint AS seconds
                FROM alerts WHERE site_id=%s AND target=%s
                  AND code IN ('agent_offline','agent_restart','agent_modbus')
                  AND (opened_at>=%s OR recovered_at IS NULL)
            )
            SELECT *,count(*) OVER() AS total,
                count(*) FILTER(WHERE opened_at>=%s) OVER(PARTITION BY code) AS occurrences,
                count(*) FILTER(WHERE outcome='open') OVER() AS ongoing,
                count(*) FILTER(WHERE outcome='automatic') OVER() AS automatic,
                round(avg(seconds) FILTER(WHERE outcome='automatic') OVER())::bigint AS mean_s
            FROM incidents ORDER BY (outcome='open') DESC,opened_at DESC,id DESC LIMIT 200""",
            (now,SITE,gid,start,start)).fetchall()
    metrics=("total","ongoing","automatic","mean_s")
    summary={k:rows[0][k] if rows else None if k=="mean_s" else 0 for k in metrics}
    for row in rows:
        for key in metrics:
            del row[key]
    return dict(now=now,summary=summary,items=rows)

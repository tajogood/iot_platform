"""Reusable model definitions. Deployment snapshots never follow later template edits."""
from datetime import datetime, timezone
import hashlib
import hmac
import json
import math
import secrets
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from pydantic import Field, ValidationError
from starlette.concurrency import run_in_threadpool

from gateway.registers import DataType, ByteOrder, width, decode
from contracts import Conversion, Sensor, Strict
from server.direct import convert, number_at
from server.gateways import Batch, PushReading
from server.ingest import connect, store_message
from server.registry import admin, log, manage, record
from transport import SITE

devices=APIRouter(prefix="/api/v1/devices")
BASE="/sensors/profiles"
BAD=(ValueError,TypeError,KeyError,OverflowError,RecursionError)


FIELD={"edge-modbus":"modbus","edge-rtu":"rtu"}


class Metric(Strict):
    code: str = Field(pattern=r"^[a-z][a-z0-9_]{0,29}$")
    label: str = Field(min_length=1,max_length=36)
    unit: Literal["degC","kW","kWh","bool","ppm","%","ug/m3","m3","count"]
    path: str = Field(default="value",max_length=120,pattern=r"^[^\s.]+(\.[^\s.]+){0,7}$")
    register: int = Field(default=0,ge=0,le=65535)
    function: Literal[3,4] = 4
    data_type: DataType = "uint16"
    byte_order: ByteOrder = "big"
    conversion: Conversion = Field(default_factory=Conversion)


class Profile(Strict):
    manufacturer: str = Field(min_length=1,max_length=40)
    model: str = Field(min_length=1,max_length=50)
    protocol: Literal["http","mqtt","modbus","edge-rtu","edge-modbus"]
    interval_s: int = Field(ge=1,le=3600)
    metrics: list[Metric] = Field(min_length=1,max_length=32)


class Deployment(Strict):
    revision: int = Field(ge=1)
    prefix: str = Field(max_length=110,pattern=r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){2}$")
    name: str = Field(min_length=1,max_length=40)
    serial: str = Field(default="",max_length=100)
    topic: str = Field(default="",max_length=256)
    address: int = Field(default=10,ge=10,le=1009)
    gateway_id: str = Field(default="",max_length=48)
    link: str = Field(default="",max_length=32)
    device: int = Field(default=1,ge=1,le=247)
    testing: bool = False


class Preview(Strict):
    profile: Profile
    sample: str = Field(max_length=65536)


def validate(p):
    for field in ["code","label"]+(["register"] if p.protocol=="modbus" or p.protocol in FIELD else []):
        if len({getattr(m,field) for m in p.metrics})!=len(p.metrics):
            raise HTTPException(422,"항목 코드, 이름 또는 레지스터가 중복되었습니다")
    occupied=set()
    for m in p.metrics:
        if p.protocol in FIELD:
            try:
                count=width(m.data_type,m.byte_order,m.register)
            except ValueError as exc:
                raise HTTPException(422,m.label+" · "+str(exc)) from exc
            for address in range(m.register,m.register+count):
                if address in occupied:
                    raise HTTPException(422,m.label+" · 레지스터 범위 중복")
                occupied.add(address)
        elif m.data_type!="uint16" or m.byte_order!="big":
            raise HTTPException(422,"현장 Modbus 전용 형식입니다")
        if m.function==3 and p.protocol!="edge-rtu":
            raise HTTPException(422,"FC03은 현장 RTU만 지원합니다")
        if p.protocol=="modbus" and m.register>999:
            raise HTTPException(422,"모의 상대 주소는 0~999입니다")
        rule=m.conversion
        if m.unit=="bool" and rule!=Conversion():
            raise HTTPException(422,"접점은 배율 1, 보정 0만 허용됩니다")
        if (p.protocol=="modbus" or p.protocol in FIELD) and (rule.factor<=0 or rule.offset or rule.operation!="value"):
            raise HTTPException(422,"Modbus는 양수 배율만 지원합니다")


def mapping(m):
    return dict(unit=m.unit,value_path=m.path,conversion=None if m.unit=="bool" else m.conversion.model_dump())


@manage.post(BASE+"/preview")
def preview(item:Preview):
    p=item.profile
    validate(p)
    try:
        data=json.loads(item.sample)
    except BAD as exc:
        raise HTTPException(422,"JSON 형식을 확인하세요") from exc
    results=[]
    for m in p.metrics:
        try:
            if p.protocol=="modbus" or p.protocol in FIELD:
                if p.protocol in FIELD:
                    words=[]
                    for i in range(width(m.data_type,m.byte_order,m.register)):
                        addr=str(m.register+i)
                        if not isinstance(data,dict) or addr not in data:
                            raise HTTPException(422,m.label+" · 주소 "+addr+" 원본값이 필요합니다")
                        words.append(data[addr])
                    try:
                        raw=decode(words,m.data_type,m.byte_order)
                    except ValueError as exc:
                        raise HTTPException(422,m.label+" · "+str(exc)) from exc
                else:
                    raw=number_at(data,str(m.register))
                value=raw*m.conversion.factor
                if not math.isfinite(value):
                    raise ValueError()
            else:
                value=convert(data,mapping(m))
        except BAD as exc:
            raise HTTPException(422,m.label+" · 경로, 숫자 형식 또는 0으로 나누기를 확인하세요") from exc
        results.append(dict(label=m.label,value=value,unit=m.unit))
    return results


@manage.get(BASE)
def listing(response:Response):
    response.headers["Cache-Control"]="no-store"
    with connect() as db:
        profiles=db.execute("SELECT id,revision,config FROM device_profiles WHERE site_id=%s ORDER BY id DESC",
                            (SITE,)).fetchall()
        deployed=db.execute("""SELECT prefix,name,profile_id,revision,config->>'protocol' AS protocol,
            config->>'model' AS model,config->>'manufacturer' AS manufacturer,
            jsonb_array_length(config->'metrics') AS count FROM profile_devices
            WHERE site_id=%s ORDER BY created_at DESC""",(SITE,)).fetchall()
        gateways=db.execute("""SELECT g.gateway_id,g.name,q.body->'remote'->'links' AS links
            FROM push_gateways g LEFT JOIN push_queue_status q USING(site_id,gateway_id)
            WHERE g.site_id=%s AND g.enabled ORDER BY g.name""",(SITE,)).fetchall()
        return dict(profiles=profiles,devices=deployed,gateways=gateways)


@manage.post(BASE)
def save(item:Profile,profile_id:int|None=None,revision:int|None=None,actor=Depends(admin)):
    validate(item)
    args=(item.manufacturer,item.model,Jsonb(item.model_dump()),SITE)
    try:
        with connect() as db:
            if profile_id is None:
                row=db.execute("""INSERT INTO device_profiles(manufacturer,model,config,site_id)
                    VALUES(%s,%s,%s,%s) RETURNING id,revision""",args).fetchone()
            else:
                row=db.execute("""UPDATE device_profiles SET manufacturer=%s,model=%s,config=%s,
                    revision=revision+1 WHERE site_id=%s AND id=%s AND revision=%s RETURNING id,revision""",
                    (*args,profile_id,revision)).fetchone()
            if not row:
                raise HTTPException(409,"프로파일이 변경되었습니다. 다시 조회하세요")
            log(db,"profile:"+str(row["id"]),actor,"프로파일 저장",row)
            return row
    except UniqueViolation as exc:
        raise HTTPException(409,"이미 등록한 제조사와 모델입니다") from exc


def key_digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


class DeploymentList(Strict):
    revision: int = Field(ge=1)
    items: list[dict] = Field(min_length=1, max_length=50)
    testing: bool = False
    commit: bool = False


def profile_for_deploy(db, profile_id, revision):
    row=db.execute("""SELECT config FROM device_profiles WHERE site_id=%s AND id=%s AND revision=%s
        FOR SHARE""",(SITE,profile_id,revision)).fetchone()
    if not row:
        raise HTTPException(409,"프로파일 버전을 다시 확인하세요")
    p=Profile.model_validate(row["config"])
    validate(p)
    db.execute("SELECT pg_advisory_xact_lock(317001)")
    return p


def expand(p,item):
    result=[]
    for m in p.metrics:
        if p.protocol in FIELD:
            if not item.gateway_id or (p.protocol=="edge-rtu" and not item.link):
                raise HTTPException(422,"현장 게이트웨이와 회선을 지정하세요")
            options=dict(source="push",address=0,gateway_id=item.gateway_id,unit=m.unit,
                         edge=dict(driver=FIELD[p.protocol],link=item.link,device=item.device,
                                   channel=m.register,data_type=m.data_type,byte_order=m.byte_order,function=m.function,multiplier=m.conversion.factor))
        elif p.protocol=="modbus":
            options=dict(source="modbus",address=item.address+m.register,scale=m.conversion.factor,unit=m.unit)
        else:
            options=dict(source="push",address=0,gateway_id="_direct" if p.protocol=="http" else "_mqtt",
                         topic=item.topic if p.protocol=="mqtt" else "",**mapping(m))
        try:
            result.append(Sensor(point_id=item.prefix+"."+m.code,name=item.name+" · "+m.label,
                interval_s=p.interval_s,model=p.manufacturer+" "+p.model,serial=item.serial,**options))
        except ValidationError as exc:
            raise HTTPException(422,m.label+" · 게이트웨이, 주소, 토픽과 단위를 확인하세요") from exc
    return result


def check_route(db,p,item):
    if p.protocol not in FIELD:
        return
    row=db.execute("""SELECT q.body->'remote'->'links' AS links,q.body->'remote'->>'typed_modbus' AS typed
        FROM push_gateways g LEFT JOIN push_queue_status q USING(site_id,gateway_id)
        WHERE g.site_id=%s AND g.gateway_id=%s AND g.enabled FOR SHARE OF g""",
        (SITE,item.gateway_id)).fetchone()
    if row and row["typed"]!="true" and any(m.data_type!="uint16" or m.byte_order!="big" for m in p.metrics):
        raise HTTPException(422,"게이트웨이 v1.6 이상 상태 보고가 필요합니다")
    if not row or (item.link and (row["links"] or {}).get(item.link)!=FIELD[p.protocol]):
        raise HTTPException(422,"활성 게이트웨이와 최근 보고된 장비 ID 및 통신 방식을 확인하세요")


def install(db,profile_id,p,item,specs,actor):
    token=secrets.token_urlsafe(32) if p.protocol=="http" else None
    if not db.execute("""INSERT INTO profile_devices(site_id,prefix,name,profile_id,revision,config,digest)
        VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
        (SITE,item.prefix,item.name,profile_id,item.revision,Jsonb(p.model_dump()),
         key_digest(token) if token else None)).rowcount:
        raise HTTPException(409,"이미 등록한 장비 ID입니다")
    points=[record(db,spec,"testing" if item.testing else "registered",actor,
                   f"프로파일 {profile_id} v{item.revision}",True) for spec in specs]
    return dict(points=points,token=token)


@manage.post(BASE+"/{profile_id}/deploy")
def deploy(profile_id:int,item:Deployment,response:Response,actor=Depends(admin)):
    response.headers["Cache-Control"]="no-store"
    with connect() as db:
        p=profile_for_deploy(db,profile_id,item.revision)
        check_route(db,p,item)
        return install(db,profile_id,p,item,expand(p,item),actor)


@manage.post(BASE+"/{profile_id}/batch")
def batch(profile_id:int,body:DeploymentList,response:Response,actor=Depends(admin)):
    response.headers["Cache-Control"]="no-store"
    with connect() as db:
        p=profile_for_deploy(db,profile_id,body.revision)
        if len(p.metrics)*len(body.items)>500:
            raise HTTPException(422,"한 번에 센서 500개까지 등록할 수 있습니다")
        errors=[]
        plan=[]
        prefixes=set()
        ids=set()
        names=set()
        addresses=set()
        routes=set()
        for i,row in enumerate(body.items,1):
            try:
                item=Deployment.model_validate({**row,"revision":body.revision,"testing":body.testing})
                specs=expand(p,item)
                check_route(db,p,item)
                if p.protocol in FIELD:
                    route=(item.gateway_id,item.link,item.device)
                    if route in routes:
                        raise HTTPException(409,"목록에 같은 회선 또는 장비의 장치 번호가 중복됩니다")
                    routes.add(route)
                if p.protocol=="mqtt":
                    from server.external_mqtt import allowed
                    if not allowed(item.topic):
                        raise HTTPException(422,"외부 MQTT 설정과 허용 토픽 접두어를 확인하세요")
                if item.prefix in prefixes or db.execute(
                    "SELECT 1 FROM profile_devices WHERE site_id=%s AND prefix=%s",(SITE,item.prefix)).fetchone():
                    raise HTTPException(409,"장비 ID 중복")
                pids=[r.point_id for r in specs]
                labels=[r.name for r in specs]
                regs=[r.address for r in specs if r.source=="modbus"]
                if ids.intersection(pids) or names.intersection(labels) or addresses.intersection(regs):
                    raise HTTPException(409,"목록 내 센서 ID, 이름 또는 통신 주소 중복")
                if db.execute("""SELECT 1 FROM points WHERE site_id=%s AND
                    (point_id=ANY(%s) OR name=ANY(%s) OR
                    (source='modbus' AND state!='disabled' AND address=ANY(%s::int[]))) LIMIT 1""",
                    (SITE,pids,labels,regs)).fetchone():
                    raise HTTPException(409,"기존 센서 ID, 이름 또는 통신 주소 중복")
                prefixes.add(item.prefix)
                ids.update(pids)
                names.update(labels)
                addresses.update(regs)
                plan.append((item,specs))
            except ValidationError as exc:
                errors.append(f"{i}행 · 입력 형식 확인 · {exc.errors()[0]['loc'][0]}")
            except HTTPException as exc:
                errors.append(f"{i}행 · {exc.detail}")
        keys={}
        if body.commit and not errors:
            for item,specs in plan:
                result=install(db,profile_id,p,item,specs,actor)
                if result["token"]:
                    keys[item.prefix]=result["token"]
        return dict(errors=errors,keys=keys,count=len(ids),registered=body.commit and not errors)


@manage.post(BASE+"/devices/{prefix}/rotate")
def rotate(prefix:str,response:Response,actor=Depends(admin)):
    token=secrets.token_urlsafe(32)
    response.headers["Cache-Control"]="no-store"
    with connect() as db:
        if not db.execute("""UPDATE profile_devices SET digest=%s WHERE site_id=%s
            AND prefix=%s AND digest IS NOT NULL""",(key_digest(token),SITE,prefix)).rowcount:
            raise HTTPException(404,"HTTP 장비를 확인하세요")
        log(db,"device:"+prefix,actor,"프로파일 장비 키 재발급",{})
        return dict(token=token)


def receive(prefix,key,mid,raw):
    with connect() as db:
        row=db.execute("""SELECT digest,config FROM profile_devices WHERE site_id=%s AND prefix=%s
            AND digest IS NOT NULL FOR SHARE""",(SITE,prefix)).fetchone()
        if not row or not hmac.compare_digest(row["digest"],key_digest(key)):
            raise HTTPException(401,"장비 키를 확인하세요")
        ids=[prefix+"."+m["code"] for m in row["config"]["metrics"]]
        points=db.execute("""SELECT point_id,spec FROM points WHERE site_id=%s AND point_id=ANY(%s)
            AND spec->>'gateway_id'='_direct' AND state IN ('testing','operating','maintenance')
            ORDER BY point_id FOR SHARE""",(SITE,ids)).fetchall()
        if not points:
            raise HTTPException(403,"센서를 시험 또는 운영 상태로 전환하세요")
        readings=[]
        now=datetime.now(timezone.utc)
        try:
            data=json.loads(raw)
            for point in points:
                readings.append(PushReading(point_id=point["point_id"],value=convert(data,point["spec"]),
                                            ts=now,quality="good"))
        except BAD as exc:
            raise HTTPException(422,"활성 항목의 측정값과 변환 설정을 확인하세요") from exc
        packet=Batch(message_id=mid,gateway_id="device:"+prefix,readings=readings)
        try:
            store_message(db,packet,raw)
        except ValueError as exc:
            raise HTTPException(409,str(exc)) from exc
        return dict(message_id=mid,count=len(readings))


@devices.post("/{prefix}/push")
async def push(prefix:str,request:Request,x_device_key:str=Header(default=""),x_message_id:UUID|None=Header(default=None)):
    if not x_device_key:
        raise HTTPException(401,"장비 키가 필요합니다")
    raw=bytearray()
    async for chunk in request.stream():
        if len(raw)+len(chunk)>65536:
            raise HTTPException(413,"최대 64 KiB까지 수신합니다")
        raw.extend(chunk)
    return await run_in_threadpool(receive,prefix,x_device_key,x_message_id or uuid4(),bytes(raw))

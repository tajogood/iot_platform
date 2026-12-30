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

from contracts import Conversion, Sensor, Strict
from server.direct import convert, number_at
from server.gateways import Batch, PushReading
from server.ingest import connect, store_message
from server.registry import admin, log, manage, record
from transport import SITE

devices=APIRouter(prefix="/api/v1/devices")
BASE="/sensors/profiles"
BAD=(ValueError,TypeError,KeyError,OverflowError,RecursionError)


class Metric(Strict):
    code: str = Field(pattern=r"^[a-z][a-z0-9_]{0,29}$")
    label: str = Field(min_length=1,max_length=36)
    unit: Literal["degC","kW","kWh","bool","ppm","%","ug/m3","m3","count"]
    path: str = Field(default="value",max_length=120,pattern=r"^[^\s.]+(\.[^\s.]+){0,7}$")
    register: int = Field(default=0,ge=0,le=999)
    conversion: Conversion = Field(default_factory=Conversion)


class Profile(Strict):
    manufacturer: str = Field(min_length=1,max_length=40)
    model: str = Field(min_length=1,max_length=50)
    protocol: Literal["http","mqtt","modbus"]
    interval_s: int = Field(ge=1,le=3600)
    metrics: list[Metric] = Field(min_length=1,max_length=32)


class Deployment(Strict):
    revision: int = Field(ge=1)
    prefix: str = Field(max_length=110,pattern=r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){2}$")
    name: str = Field(min_length=1,max_length=40)
    serial: str = Field(default="",max_length=100)
    topic: str = Field(default="",max_length=256)
    address: int = Field(default=10,ge=10,le=1009)
    testing: bool = False


class Preview(Strict):
    profile: Profile
    sample: str = Field(max_length=65536)


def validate(p):
    for field in ["code","label"]+(["register"] if p.protocol=="modbus" else []):
        if len({getattr(m,field) for m in p.metrics})!=len(p.metrics):
            raise HTTPException(422,"항목 코드, 이름 또는 레지스터가 중복되었습니다")
    for m in p.metrics:
        rule=m.conversion
        if m.unit=="bool" and rule!=Conversion():
            raise HTTPException(422,"접점은 배율 1, 보정 0만 허용됩니다")
        if p.protocol=="modbus" and (rule.factor<=0 or rule.offset or rule.operation!="value"):
            raise HTTPException(422,"모의 Modbus는 양수 배율만 지원합니다")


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
            if p.protocol=="modbus":
                value=number_at(data,str(m.register))*m.conversion.factor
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
        return dict(profiles=profiles,devices=deployed)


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


@manage.post(BASE+"/{profile_id}/deploy")
def deploy(profile_id:int,item:Deployment,response:Response,actor=Depends(admin)):
    response.headers["Cache-Control"]="no-store"
    with connect() as db:
        row=db.execute("""SELECT config FROM device_profiles WHERE site_id=%s AND id=%s AND revision=%s
            FOR SHARE""",(SITE,profile_id,item.revision)).fetchone()
        if not row:
            raise HTTPException(409,"프로파일 버전을 다시 확인하세요")
        p=Profile.model_validate(row["config"])
        validate(p)
        db.execute("SELECT pg_advisory_xact_lock(317001)")
        token=secrets.token_urlsafe(32) if p.protocol=="http" else None
        if not db.execute("""INSERT INTO profile_devices(site_id,prefix,name,profile_id,revision,config,digest)
            VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            (SITE,item.prefix,item.name,profile_id,item.revision,Jsonb(row["config"]),
             key_digest(token) if token else None)).rowcount:
            raise HTTPException(409,"이미 등록한 장비 ID입니다")
        result=[]
        for m in p.metrics:
            if p.protocol=="modbus":
                options=dict(source="modbus",address=item.address+m.register,scale=m.conversion.factor,unit=m.unit)
            else:
                options=dict(source="push",address=0,gateway_id="_direct" if token else "_mqtt",
                             topic="" if token else item.topic,**mapping(m))
            try:
                spec=Sensor(point_id=item.prefix+"."+m.code,name=item.name+" · "+m.label,
                    interval_s=p.interval_s,model=p.manufacturer+" "+p.model,serial=item.serial,**options)
            except ValidationError as exc:
                raise HTTPException(422,m.label+" · 토픽 또는 모의 주소와 단위를 확인하세요") from exc
            result.append(record(db,spec,"testing" if item.testing else "registered",actor,
                                 f"프로파일 {profile_id} v{item.revision}",True))
        return dict(points=result,token=token)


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

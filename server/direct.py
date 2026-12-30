"""Sensor-specific HTTP input. The authenticated path fixes the destination."""
from datetime import datetime, timezone
import hashlib
import hmac
import json
import math
from uuid import UUID, uuid4

from fastapi import APIRouter, Header, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from server.ingest import connect, store_message
from server.gateways import Batch, PushReading
from transport import SITE

direct = APIRouter(prefix="/api/v1/sensors")


def number_at(data,path,boolean=False):
    value=data
    for field in path.split("."):
        value=value[field]
    if isinstance(value,bool) and not boolean:
        raise ValueError()
    value=float(value)
    if not math.isfinite(value) or (boolean and value not in (0,1)):
        raise ValueError()
    return value


def convert(data,spec):
    value=number_at(data,spec["value_path"],spec["unit"]=="bool")
    rule=spec.get("conversion")
    if not rule:
        return value
    op=rule["operation"]
    if op!="value":
        rhs=number_at(data,rule["operand"])
        if op=="add":
            value+=rhs
        elif op=="subtract":
            value-=rhs
        elif op=="multiply":
            value*=rhs
        elif op=="divide" and rhs!=0:
            value/=rhs
        else:
            raise ValueError()
    value=value*rule["factor"]+rule["offset"]
    if not math.isfinite(value):
        raise ValueError()
    return value


def extract_value(raw,spec):
    return convert(json.loads(raw),spec)


def receive(pid, key, message_id, raw):
    with connect() as db:
        row = db.execute("""SELECT p.state,p.spec,k.digest FROM points p
            JOIN sensor_push_keys k USING(site_id,point_id)
            WHERE p.site_id=%s AND p.point_id=%s AND p.source='push'
            AND p.spec->>'gateway_id'='_direct' FOR SHARE OF p,k""",(SITE,pid)).fetchone()
        if not row or not hmac.compare_digest(row["digest"],hashlib.sha256(key.encode()).hexdigest()):
            raise HTTPException(401,"센서 키를 확인하세요")
        if row["state"] not in ("testing","operating","maintenance"):
            raise HTTPException(403,"시험 또는 운영 상태로 전환하세요")
        try:
            value=extract_value(raw,row["spec"])
        except (ValueError,KeyError,TypeError,OverflowError,RecursionError):
            raise HTTPException(422,"측정값 경로와 숫자 형식을 확인하세요")
        reading=PushReading(point_id=pid,ts=datetime.now(timezone.utc),value=value,quality="good")
        batch=Batch(message_id=message_id,gateway_id="direct:"+pid,readings=[reading])
        try:
            # Digest the original bytes so retries are independent of server time.
            store_message(db,batch,bytes(raw))
        except ValueError as exc:
            raise HTTPException(409,str(exc))
    return {"message_id":message_id,"point_id":pid,"value":value}


@direct.post("/{pid}/push")
async def push(pid:str,request:Request,x_sensor_key:str=Header(default=""),
               x_message_id:UUID|None=Header(default=None)):
    if not x_sensor_key:
        raise HTTPException(401,"센서 키가 필요합니다")
    body=bytearray()
    async for chunk in request.stream():
        if len(body)+len(chunk)>65536:
            raise HTTPException(413,"JSON 본문은 최대 64 KiB입니다")
        body.extend(chunk)
    return await run_in_threadpool(receive,pid,x_sensor_key,x_message_id or uuid4(),body)

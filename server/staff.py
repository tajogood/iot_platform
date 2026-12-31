"""Facility-scoped staff use a separate, narrow API. No global console fallback."""
import base64
import binascii
import hashlib
import hmac
import os
import secrets
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import Field, StrictBool

from contracts import Strict
from server.controls import Order, enqueue
from server.ingest import connect
from server.inventory import lock
from server.registry import Account, admin, log, manage
from transport import SITE

staff=APIRouter(prefix="/api/v1/staff")


class Grant(Account):
    facilities: list[int] = Field(max_length=200)
    can_control: StrictBool = False
    version: UUID | None = None
    action: Literal["save","suspend","renew"]="save"


class Note(Strict):
    point_id: str = Field(min_length=1,max_length=150)
    note: str = Field(min_length=1,max_length=300)


@manage.get("/inventory/team")
def team(response:Response, actor=Depends(admin)):
    response.headers["Cache-Control"]="no-store"
    with connect() as db:
        members=db.execute("""SELECT actor,role,facilities,can_control,enabled,access_version AS version
            FROM console_users WHERE site_id=%s ORDER BY actor""",(SITE,)).fetchall()
        places=db.execute("""SELECT f.id,c.name||' / '||f.name AS name FROM inventory_nodes f
            JOIN inventory_nodes c ON f.site_id=c.site_id AND f.parent_id=c.id
            WHERE f.site_id=%s AND f.depth=2 ORDER BY c.name,f.name""",(SITE,)).fetchall()
        events=db.execute("""SELECT actor,kind,detail->>'username' AS username,happened_at
            FROM device_history WHERE site_id=%s AND point_id='@team' ORDER BY id DESC LIMIT 20""",
            (SITE,)).fetchall()
        return dict(actor=actor,members=members,places=places,events=events)


@manage.post("/inventory/team")
def grant(item:Grant,response:Response,actor=Depends(admin)):
    response.headers["Cache-Control"]="no-store"
    if item.username in ("bootstrap","system",".","..",actor):
        raise HTTPException(422,"본인 또는 예약된 계정은 변경할 수 없습니다")
    if os.getenv("CONSOLE_LOGIN")!="yes":
        raise HTTPException(403,"콘솔 로그인을 켠 뒤 계정을 관리하세요")
    key=secrets.token_urlsafe(32)
    with connect() as db:
        lock(db)
        old=db.execute("""SELECT role,facilities,can_control,access_version FROM console_users
            WHERE site_id=%s AND actor=%s FOR UPDATE""",(SITE,item.username)).fetchone()
        if (old and item.version!=old["access_version"]) or (not old and (item.version or item.action!="save")):
            raise HTTPException(409,"이미 사용 중인 ID이거나 권한이 변경되었습니다. 다시 조회하세요.")
        enabled=item.action!="suspend"
        if item.action=="save":
            facilities=sorted(set(item.facilities)) if item.role!="admin" else None
            if item.role=="admin" and item.facilities or item.can_control and item.role!="operator":
                raise HTTPException(422,"역할에 맞는 권한을 선택하세요")
            if facilities is not None:
                count=db.execute("""SELECT count(*) AS n FROM inventory_nodes
                    WHERE site_id=%s AND depth=2 AND id=ANY(%s)""",(SITE,facilities)).fetchone()["n"]
                if not facilities or count!=len(facilities):
                    raise HTTPException(422,"접근 가능한 사업장을 선택하세요")
            role,control=item.role,item.can_control
        else:
            role,facilities,control=old["role"],old["facilities"],old["can_control"]
        digest=hashlib.sha256(key.encode()).hexdigest()
        if old:
            db.execute("""UPDATE console_users SET role=%s,facilities=%s,can_control=%s,
                digest=%s,enabled=%s,access_version=gen_random_uuid() WHERE site_id=%s AND actor=%s""",
                (role,facilities,control,digest,enabled,SITE,item.username))
        else:
            db.execute("""INSERT INTO console_users(site_id,actor,role,digest,facilities,can_control)
                VALUES(%s,%s,%s,%s,%s,%s)""",(SITE,item.username,role,digest,facilities,control))
        kind={"suspend":"계정 정지","renew":"접속 키 재발급","save":"권한 변경" if old else "계정 발급"}[item.action]
        log(db,"@team",actor,kind,dict(username=item.username,role=role,facilities=facilities,can_control=control))
        return {"key":key if enabled else None}


def identity(db,request):
    if (os.getenv("CONSOLE_LOGIN")!="yes" or request.headers.get("sec-fetch-site")!="same-origin"
            or request.headers.get("x-sensor-console")!="1"):
        raise HTTPException(403,"콘솔 접근이 필요합니다")
    try:
        scheme,token=request.headers.get("authorization","").split()
        actor,key=base64.b64decode(token,validate=True).decode("ascii").split(":",1)
        if scheme.lower()!="basic" or not key:
            raise ValueError()
    except (ValueError,binascii.Error):
        raise HTTPException(401,"다시 로그인하세요")
    if actor=="bootstrap" and hmac.compare_digest(key,os.getenv("ADMIN_API_KEY","")):
        return dict(facilities=None)
    user=db.execute("""SELECT * FROM console_users WHERE site_id=%s AND actor=%s AND enabled FOR SHARE""",
                    (SITE,actor)).fetchone()
    if not user or not hmac.compare_digest(user["digest"],hashlib.sha256(key.encode()).hexdigest()):
        raise HTTPException(401,"다시 로그인하세요")
    return user


POINTS="""SELECT p.point_id,p.name,p.spec->>'unit' AS unit,p.state,
    f.name AS facility,z.name AS zone,r.ts,r.value,r.quality
    FROM inventory_nodes f JOIN inventory_nodes z ON z.site_id=f.site_id AND z.parent_id=f.id AND z.depth=3
    JOIN inventory_assignments a ON a.site_id=z.site_id AND a.zone_id=z.id
    JOIN points p ON p.site_id=a.site_id AND a.asset=CASE
      WHEN p.spec->>'gateway_id' IN ('_mqtt','_direct') THEN 'sensor:'||p.point_id
      ELSE 'gateway:'||coalesce(p.spec->>'gateway_id','gw-01') END
    LEFT JOIN LATERAL (SELECT ts,value,quality FROM readings
        WHERE site_id=p.site_id AND point_id=p.point_id AND ts>=a.visible_from AND received_at>=a.visible_from
        ORDER BY ts DESC LIMIT 1) r ON true
    WHERE f.site_id=%s AND f.depth=2 AND f.id=ANY(%s)"""
GATEWAYS="""SELECT g.gateway_id,g.name,f.name AS facility,g.outputs,
    coalesce(g.enabled AND g.control_seen>clock_timestamp()-interval '15 seconds',false) AS ready
    FROM inventory_nodes f JOIN inventory_nodes z ON z.site_id=f.site_id AND z.parent_id=f.id AND z.depth=3
    JOIN inventory_assignments a ON a.site_id=z.site_id AND a.zone_id=z.id
    JOIN push_gateways g ON g.site_id=a.site_id AND a.asset='gateway:'||g.gateway_id
    WHERE f.site_id=%s AND f.depth=2 AND f.id=ANY(%s)"""


@staff.get("/session")
def session(request:Request,response:Response):
    response.headers["Cache-Control"]="no-store"
    if os.getenv("CONSOLE_LOGIN")!="yes":
        return {"scoped":False}
    with connect() as db:
        user=identity(db,request)
        if user["facilities"] is None:
            return {"scoped":False}
        args=(SITE,user["facilities"])
        points=db.execute(POINTS+" ORDER BY f.name,z.name,p.name",args).fetchall()
        control=user["role"]=="operator" and user["can_control"]
        return dict(scoped=True,actor=user["actor"],role=user["role"],points=points,can_control=control,
                    gateways=db.execute(GATEWAYS,args).fetchall() if control else [])


@staff.post("/notes")
def note(item:Note,request:Request):
    with connect() as db:
        lock(db)
        u=identity(db,request)
        if (not u["facilities"] or u["role"]!="operator" or not db.execute(
            POINTS+" AND p.point_id=%s",(SITE,u["facilities"],item.point_id)).fetchone()):
            raise HTTPException(403,"이 센서에 점검 기록을 남길 권한이 없습니다")
        log(db,item.point_id,u["actor"],"현장 점검",dict(note=item.note))
        return {"ok":True}


@staff.post("/commands/{gid}")
def command(gid:str,item:Order,request:Request):
    with connect() as db:
        lock(db)
        u=identity(db,request)
        if (not u["facilities"] or u["role"]!="operator" or not u["can_control"] or not db.execute(
            GATEWAYS+" AND g.gateway_id=%s",(SITE,u["facilities"],gid)).fetchone()):
            raise HTTPException(403,"이 장비를 제어할 권한이 없습니다")
        return enqueue(db,gid,item,u["actor"])

"""Customer read access is separate from all operator accounts and device keys."""
import hashlib
import hmac
import os
import secrets
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from fastapi.responses import FileResponse
from psycopg.errors import UniqueViolation
from pydantic import Field
from psycopg.types.json import Jsonb

from contracts import Strict
from server.ingest import connect
from server.registry import admin, log, manage
from transport import SITE

customers=APIRouter()
PRIVATE={"Cache-Control":"no-store"}


class Reader(Strict):
    username: str = Field(pattern=r"^[a-z][a-z0-9_.-]{2,39}$")
    customer_id: int = Field(gt=0)


class Change(Strict):
    action: Literal["rotate","revoke"]
    revision: int = Field(ge=1)


def digest(key):
    return hashlib.sha256(key.encode()).hexdigest()


def require_protected_console():
    if os.getenv("CONSOLE_LOGIN")!="yes":
        raise HTTPException(403,"운영 콘솔 인증이 꺼져 있어 고객 포털을 사용할 수 없습니다")


@manage.post("/inventory/readers")
def create_reader(item:Reader,response:Response,actor=Depends(admin)):
    require_protected_console()
    if item.username=="bootstrap":
        raise HTTPException(422,"다른 고객 계정 ID를 입력하세요")
    key=secrets.token_urlsafe(32)
    try:
        with connect() as db:
            if not db.execute("SELECT 1 FROM inventory_nodes WHERE site_id=%s AND id=%s AND depth=1",
                              (SITE,item.customer_id)).fetchone():
                raise HTTPException(422,"고객사를 선택하세요")
            db.execute("""INSERT INTO customer_readers(site_id,username,customer_id,digest)
                          VALUES(%s,%s,%s,%s)""",(SITE,item.username,item.customer_id,digest(key)))
            log(db,"@inventory",actor,"고객 계정 발급",dict(name=item.username,customer_id=item.customer_id))
    except UniqueViolation:
        raise HTTPException(409,"사용 중이거나 폐기된 계정 ID입니다")
    response.headers.update(PRIVATE)
    return dict(username=item.username,key=key)


@manage.put("/inventory/readers/{username}")
def change_reader(username:str,change:Change,response:Response,actor=Depends(admin)):
    key=None
    if change.action=="rotate":
        require_protected_console()
        key=secrets.token_urlsafe(32)
    with connect() as db:
        row=db.execute("""UPDATE customer_readers SET digest=%s,revision=revision+1,
            updated_at=clock_timestamp() WHERE site_id=%s AND username=%s AND revision=%s
            AND digest IS NOT NULL RETURNING customer_id""",
            (digest(key) if key else None,SITE,username,change.revision)).fetchone()
        if not row:
            raise HTTPException(409,"계정 상태가 변경되었습니다. 목록을 새로고침하세요")
        log(db,"@inventory",actor,"고객 키 재발급" if key else "고객 계정 폐기",
            dict(name=username,customer_id=row["customer_id"]))
    response.headers.update(PRIVATE)
    return dict(username=username,key=key)


@customers.get("/customer",include_in_schema=False)
def customer_page():
    require_protected_console()
    return FileResponse("web/dist/reader.html",headers={**PRIVATE,
        "Content-Security-Policy":"default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"})


def scope(db,x_customer_id,x_customer_key):
    account=db.execute("""SELECT r.digest,r.dashboard,r.dashboard_revision,r.customer_id,n.name,tp.history_days FROM customer_readers r
        JOIN inventory_nodes n ON n.site_id=r.site_id AND n.id=r.customer_id AND n.depth=1
        LEFT JOIN tenant_policy tp ON tp.site_id=r.site_id AND tp.customer_id=r.customer_id
        WHERE coalesce(tp.enabled,true) AND r.site_id=%s AND r.username=%s AND r.digest IS NOT NULL""",
        (SITE,x_customer_id)).fetchone()
    if not account or not x_customer_key or not hmac.compare_digest(account["digest"],digest(x_customer_key)):
        raise HTTPException(401,"고객 계정 ID와 접속 키를 확인하세요")
    points=db.execute("""SELECT p.point_id,p.name,p.state,p.spec->>'unit' AS unit,
        (p.spec->>'interval_s')::int AS period,z.name AS zone,f.name AS facility,
        f.id AS facility_id,z.id AS zone_id,greatest(a.visible_from,now()-make_interval(days=>%s)) AS visible_from,
        r.ts,r.value,r.quality,r.received_at
        FROM inventory_nodes f JOIN inventory_nodes z ON z.site_id=f.site_id AND z.parent_id=f.id AND z.depth=3
        JOIN inventory_assignments a ON a.site_id=z.site_id AND a.zone_id=z.id
        JOIN points p ON p.site_id=a.site_id AND a.asset=CASE
            WHEN p.spec->>'gateway_id' IN ('_mqtt','_direct') THEN 'sensor:'||p.point_id
            ELSE 'gateway:'||coalesce(p.spec->>'gateway_id','gw-01') END
        LEFT JOIN LATERAL (SELECT ts,value,quality,received_at FROM readings
            WHERE site_id=p.site_id AND point_id=p.point_id AND ts>=greatest(a.visible_from,now()-make_interval(days=>%s))
            AND received_at>=a.visible_from ORDER BY ts DESC LIMIT 1) r ON true
        WHERE f.site_id=%s AND f.depth=2 AND f.parent_id=%s ORDER BY f.name,z.name,p.name""",
        (account["history_days"],account["history_days"],SITE,account["customer_id"])).fetchall()
    return account,points


@customers.get("/api/v1/customer/overview")
def overview(response:Response,point_id:str|None=None,x_customer_id:str=Header(default=""),
             x_customer_key:str=Header(default="")):
    require_protected_console()
    response.headers.update(PRIVATE)
    with connect() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        account,points=scope(db,x_customer_id,x_customer_key)
        ids={p["point_id"] for p in points}
        prefs=account["dashboard"]
        dashboard={key:[pid for pid in prefs.get(key,[]) if pid in ids] for key in ("order","hidden")}
        dashboard.update(compact=prefs.get("compact",False),revision=account["dashboard_revision"])
        history=[]
        if point_id is not None:
            match=next((r for r in points if r["point_id"]==point_id),None)
            if not match:
                raise HTTPException(404,"센서를 찾을 수 없습니다")
            history=db.execute("""SELECT ts,value,quality,received_at FROM readings WHERE site_id=%s
                AND point_id=%s AND ts>=%s AND received_at>=%s ORDER BY ts DESC LIMIT 60""",
                (SITE,point_id,match["visible_from"],match["visible_from"])).fetchall()
        return dict(dashboard=dashboard,customer=account["name"],points=points,history=history,selected=point_id,
                    now=db.execute("SELECT now() AS ts").fetchone()["ts"])


class Dashboard(Strict):
    order: list[str] = Field(max_length=10000)
    hidden: list[str] = Field(max_length=10000)
    compact: bool
    revision: int = Field(ge=0)


@customers.put("/api/v1/customer/dashboard")
def save_dashboard(item:Dashboard,response:Response,x_customer_id:str=Header(default=""),
                   x_customer_key:str=Header(default="")):
    require_protected_console()
    response.headers.update(PRIVATE)
    with connect() as db:
        account,points=scope(db,x_customer_id,x_customer_key)
        ids={p["point_id"] for p in points}
        for values in (item.order,item.hidden):
            if len(set(values))!=len(values) or not set(values)<=ids:
                raise HTTPException(422,"센서 배정 목록을 다시 확인하세요")
        row=db.execute("""UPDATE customer_readers SET dashboard=%s,dashboard_revision=dashboard_revision+1
            WHERE site_id=%s AND username=%s AND digest=%s AND dashboard_revision=%s
            RETURNING dashboard_revision""",
            (Jsonb(item.model_dump(exclude={"revision"})),SITE,x_customer_id,account["digest"],item.revision)).fetchone()
        if not row:
            raise HTTPException(409,"대시보드가 변경되었습니다. 새로고침 후 다시 편집하세요")
        return dict(revision=row["dashboard_revision"])

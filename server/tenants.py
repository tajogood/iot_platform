"""Shared customer policy for inventory and ingestion-facing management."""
from uuid import UUID
from fastapi import Depends, HTTPException, Response
from pydantic import Field, StrictBool
from contracts import Strict
from server.ingest import connect
from server.inventory import lock
from server.registry import admin, log, manage
from transport import SITE


class Policy(Strict):
    customer_id:int
    enabled:StrictBool
    sensor_limit:int=Field(ge=0,le=1000000)
    history_days:int=Field(ge=1,le=3650)
    version:UUID|None=None


def companies(db):
    return db.execute("""SELECT n.id,n.name,p.version,coalesce(p.enabled,true) AS enabled,
        p.sensor_limit,p.history_days,
        (SELECT count(*) FROM tenant_points t WHERE t.site_id=n.site_id AND t.customer_id=n.id) AS sensors,
        (SELECT count(*) FROM inventory_nodes f WHERE f.site_id=n.site_id AND f.parent_id=n.id) AS facilities,
        (SELECT count(*) FROM console_users u WHERE u.site_id=n.site_id AND u.tenant_id=n.id AND u.enabled) AS members
        FROM inventory_nodes n LEFT JOIN tenant_policy p ON p.site_id=n.site_id AND p.customer_id=n.id
        WHERE n.site_id=%s AND n.depth=1 ORDER BY n.name""",(SITE,)).fetchall()


def check_limit(db,customer):
    if customer is None:
        return
    row=db.execute("""SELECT sensor_limit FROM tenant_policy WHERE site_id=%s AND customer_id=%s
        AND sensor_limit<(SELECT count(*) FROM tenant_points WHERE site_id=%s AND customer_id=%s)""",
        (SITE,customer,SITE,customer)).fetchone()
    if row:
        raise HTTPException(409,"고객사 센서 한도를 초과합니다. 사용량과 한도를 확인하세요.")


@manage.get("/inventory/tenants")
def summary(response:Response):
    response.headers["Cache-Control"]="no-store"
    with connect() as db:
        return companies(db)


@manage.post("/inventory/tenants")
def policy(item:Policy,actor=Depends(admin)):
    with connect() as db:
        lock(db)
        db.execute("SELECT pg_advisory_xact_lock(317001)")
        current=next((x for x in companies(db) if x["id"]==item.customer_id),None)
        if not current or current["version"]!=item.version:
            raise HTTPException(409,"고객사 설정을 다시 조회하세요")
        if current["sensors"]>item.sensor_limit:
            raise HTTPException(409,"현재 등록된 센서 수보다 낮게 설정할 수 없습니다")
        db.execute("""INSERT INTO tenant_policy(site_id,customer_id,enabled,sensor_limit,history_days)
            VALUES(%s,%s,%s,%s,%s) ON CONFLICT(site_id,customer_id) DO UPDATE SET
            enabled=excluded.enabled,sensor_limit=excluded.sensor_limit,history_days=excluded.history_days,
            version=gen_random_uuid()""",(SITE,item.customer_id,item.enabled,item.sensor_limit,item.history_days))
        log(db,"@inventory",actor,"고객사 정책 변경",item.model_dump(mode="json"))
        return {"ok":True}

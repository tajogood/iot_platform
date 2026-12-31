"""Administrative grouping within the existing data collection site."""
from fastapi import Depends, HTTPException
from psycopg.errors import UniqueViolation
from pydantic import Field

from contracts import Strict
from server.ingest import connect
from server.registry import admin, log, manage
from transport import GATEWAY, SITE


class Node(Strict):
    parent_id: int | None = None
    name: str = Field(min_length=1,max_length=80)


class Rename(Strict):
    name: str = Field(min_length=1,max_length=80)
    revision: int = Field(ge=1)


class Asset(Strict):
    key: str = Field(min_length=1,max_length=180)
    revision: int = Field(ge=0)


class Move(Strict):
    zone_id: int | None
    assets: list[Asset] = Field(min_length=1,max_length=500)


def layout(db):
    nodes=db.execute("""SELECT id,parent_id,depth,name,revision FROM inventory_nodes
        WHERE site_id=%s ORDER BY depth,lower(name),id""",(SITE,)).fetchall()
    lookup={}
    for n in nodes:
        parent=lookup.get(n["parent_id"])
        n["path"]=(parent["path"]+" / " if parent else "")+n["name"]
        n["ancestors"]=(parent["ancestors"] if parent else [])+[n["id"]]
        lookup[n["id"]]=n
    placements={r["asset"]:r for r in db.execute(
        "SELECT asset,zone_id,revision FROM inventory_assignments WHERE site_id=%s",(SITE,))}
    return nodes,placements


def asset_key(gid,pid):
    return "sensor:"+pid if gid in ("_direct","_mqtt") else "gateway:"+(gid or GATEWAY)


def assets(db,placements):
    items={}
    def add(key,name,kind):
        assigned=placements.get(key,{})
        items[key]=dict(key=key,name=name,kind=kind,points=[],
                        zone_id=assigned.get("zone_id"),revision=assigned.get("revision",0))
    add("gateway:"+GATEWAY,"기본 게이트웨이","게이트웨이")
    for g in db.execute("SELECT gateway_id,name FROM push_gateways WHERE site_id=%s ORDER BY name",(SITE,)):
        add("gateway:"+g["gateway_id"],g["name"],"게이트웨이")
    for p in db.execute("""SELECT name,point_id,spec->>'gateway_id' AS gid,state
        FROM points WHERE site_id=%s ORDER BY name""",(SITE,)):
        key=asset_key(p["gid"],p["point_id"])
        if key.startswith("sensor:"):
            add(key,p["name"],"외부 MQTT" if p["gid"]=="_mqtt" else "직접 PUSH")
        items[key]["points"].append(p)
    return items


@manage.get("/inventory")
def inventory():
    with connect() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        nodes,placements=layout(db)
        history=db.execute("""SELECT actor,kind,detail,happened_at FROM device_history
            WHERE site_id=%s AND point_id='@inventory' ORDER BY id DESC LIMIT 30""",(SITE,)).fetchall()
        readers=db.execute("""SELECT username,customer_id,revision,digest IS NOT NULL AS active
            FROM customer_readers WHERE site_id=%s ORDER BY username""",(SITE,)).fetchall()
        return dict(readers=readers,nodes=nodes,assets=list(assets(db,placements).values()),history=history)


def lock(db):
    db.execute("SELECT pg_advisory_xact_lock(417013)")


@manage.post("/inventory/nodes")
def create_node(item:Node,actor=Depends(admin)):
    try:
        with connect() as db:
            lock(db)
            depth=1
            if item.parent_id is not None:
                parent=db.execute("SELECT depth FROM inventory_nodes WHERE site_id=%s AND id=%s",
                                  (SITE,item.parent_id)).fetchone()
                if not parent or parent["depth"]>=3:
                    raise HTTPException(422,"상위 고객사 또는 사업장을 확인하세요")
                depth=parent["depth"]+1
            row=db.execute("""INSERT INTO inventory_nodes(site_id,parent_id,depth,name)
                VALUES(%s,%s,%s,%s) RETURNING id""",(SITE,item.parent_id,depth,item.name)).fetchone()
            log(db,"@inventory",actor,["고객사 등록","사업장 등록","구역 등록"][depth-1],
                dict(id=row["id"],name=item.name,parent_id=item.parent_id))
            return row
    except UniqueViolation:
        raise HTTPException(409,"같은 위치에 이미 등록된 이름입니다")


@manage.put("/inventory/nodes/{node_id}")
def rename(node_id:int,item:Rename,actor=Depends(admin)):
    try:
        with connect() as db:
            lock(db)
            old=db.execute("SELECT name FROM inventory_nodes WHERE site_id=%s AND id=%s AND revision=%s",
                           (SITE,node_id,item.revision)).fetchone()
            if not old:
                raise HTTPException(409,"목록을 새로고침한 뒤 다시 시도하세요")
            db.execute("UPDATE inventory_nodes SET name=%s,revision=revision+1 WHERE site_id=%s AND id=%s",
                       (item.name,SITE,node_id))
            log(db,"@inventory",actor,"이름 변경",dict(id=node_id,old=old["name"],name=item.name))
            return {"id":node_id}
    except UniqueViolation:
        raise HTTPException(409,"같은 위치에 이미 등록된 이름입니다")


@manage.put("/inventory/placements")
def move(item:Move,actor=Depends(admin)):
    with connect() as db:
        lock(db)
        nodes,placements=layout(db)
        owners={n["id"]:n["ancestors"][0] for n in nodes if n["depth"]==3}
        zones={n["id"]:n["path"] for n in nodes if n["depth"]==3}
        if item.zone_id is not None and item.zone_id not in zones:
            raise HTTPException(422,"장비는 구역에만 배치할 수 있습니다")
        catalog=assets(db,placements)
        if len({a.key for a in item.assets})!=len(item.assets):
            raise HTTPException(422,"장비가 중복되었습니다")
        moved=0
        for a in item.assets:
            current=catalog.get(a.key)
            if not current or current["revision"]!=a.revision:
                raise HTTPException(409,"장비 목록이 변경되었습니다. 새로고침하세요")
            if current["zone_id"]==item.zone_id:
                continue
            db.execute("""INSERT INTO inventory_assignments(site_id,asset,zone_id) VALUES(%s,%s,%s)
                ON CONFLICT(site_id,asset) DO UPDATE SET zone_id=excluded.zone_id,
                revision=inventory_assignments.revision+1,
                visible_from=CASE WHEN %s THEN inventory_assignments.visible_from ELSE clock_timestamp() END""",
                (SITE,a.key,item.zone_id,owners.get(current["zone_id"])==owners.get(item.zone_id)))
            log(db,"@inventory",actor,"장비 배치",dict(key=a.key,name=current["name"],
                origin=zones.get(current["zone_id"],"미배정"),destination=zones.get(item.zone_id,"미배정")))
            moved+=1
        if moved:
            from server.tenants import check_limit
            db.execute("SELECT pg_advisory_xact_lock(317001)")
            check_limit(db,owners.get(item.zone_id))
        return {"moved":moved}

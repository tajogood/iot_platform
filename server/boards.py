"""Facility dashboards for authenticated administrators."""
from typing import Literal

from fastapi import Depends, HTTPException, Response
from psycopg.types.json import Jsonb
from pydantic import Field

from contracts import Strict
from server.controls import Order, enqueue
from server.ingest import connect
from server.inventory import lock
from server.registry import admin, log, manage
from transport import SITE, GATEWAY


class Widget(Strict):
    kind: Literal["temperature","gauge","chart","alarms","control"]
    target: str = Field(default="",max_length=160)
    title: str = Field(default="",max_length=60)
    wide: bool = False
    low: float = -10
    high: float = 50


class Board(Strict):
    revision: int = Field(ge=0)
    widgets: list[Widget] = Field(max_length=36)


class RequestCommand(Strict):
    revision: int = Field(ge=1)
    gateway: str = Field(max_length=48)
    order: Order


@manage.get("/inventory/boards")
def facilities():
    with connect() as db:
        return db.execute("""SELECT f.id,c.name AS customer,f.name FROM inventory_nodes f
            JOIN inventory_nodes c ON c.site_id=f.site_id AND c.id=f.parent_id
            WHERE f.site_id=%s AND f.depth=2 ORDER BY c.name,f.name""",(SITE,)).fetchall()


def board(db,fid):
    row=db.execute("""SELECT coalesce(b.revision,0) AS revision,coalesce(b.widgets,'[]') AS widgets
        FROM inventory_nodes f LEFT JOIN facility_boards b ON f.site_id=b.site_id AND f.id=b.facility_id
        WHERE f.site_id=%s AND f.id=%s AND f.depth=2""",(SITE,fid)).fetchone()
    if not row:
        raise HTTPException(404,"사업장을 확인하세요")
    return row


def catalog(db,fid):
    points=db.execute("""SELECT p.point_id,p.name,p.state,p.spec->>'unit' AS unit,
        (p.spec->>'interval_s')::int AS period,z.name AS zone,a.visible_from
        FROM inventory_nodes z JOIN inventory_assignments a ON z.site_id=a.site_id AND a.zone_id=z.id
        JOIN points p ON p.site_id=a.site_id AND a.asset=CASE
          WHEN p.spec->>'gateway_id' IN ('_direct','_mqtt') THEN 'sensor:'||p.point_id
          ELSE 'gateway:'||coalesce(p.spec->>'gateway_id',%s) END
        WHERE z.site_id=%s AND z.depth=3 AND z.parent_id=%s ORDER BY z.name,p.name""",
        (GATEWAY,SITE,fid)).fetchall()
    devices=db.execute("""SELECT g.gateway_id,g.outputs,z.name AS zone,g.name,a.visible_from,
        g.enabled AND coalesce(g.control_seen>clock_timestamp()-interval '15 seconds',false) AS ready
        FROM inventory_nodes z JOIN inventory_assignments a ON a.site_id=z.site_id AND a.zone_id=z.id
        JOIN push_gateways g ON g.site_id=a.site_id AND a.asset='gateway:'||g.gateway_id
        WHERE z.site_id=%s AND z.depth=3 AND z.parent_id=%s ORDER BY z.name,g.name""",(SITE,fid)).fetchall()
    outputs=[]
    for g in devices:
        for o in g["outputs"]:
            outputs.append(dict(target=g["gateway_id"]+"/"+o["channel"],gateway=g["gateway_id"],
                zone=g["zone"],device=g["name"],ready=g["ready"],output=o,visible_from=g["visible_from"]))
    return points,outputs


@manage.get("/inventory/boards/{fid}")
def read(fid:int,response:Response):
    response.headers["Cache-Control"]="no-store"
    with connect() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        data=board(db,fid)
        points,outputs=catalog(db,fid)
        charts={w["target"] for w in data["widgets"] if w["kind"]=="chart"}
        ids=[p["point_id"] for p in points]
        since=[p["visible_from"] for p in points]
        samples={pid:[] for pid in ids}
        for r in db.execute("""SELECT s.point_id,v.* FROM unnest(%s::text[],%s::timestamptz[]) s(point_id,since)
            CROSS JOIN LATERAL (SELECT ts,value,quality FROM readings
                WHERE site_id=%s AND point_id=s.point_id AND ts>=s.since AND received_at>=s.since
                ORDER BY ts DESC LIMIT CASE WHEN s.point_id=ANY(%s::text[]) THEN 60 ELSE 1 END) v
            ORDER BY v.ts DESC""",(ids,since,SITE,list(charts))):
            samples[r.pop("point_id")].append(r)
        for p in points:
            p["samples"]=samples[p["point_id"]]
        alarms=db.execute("""SELECT a.id,a.title,a.target,a.opened_at,count(*) OVER() AS total
            FROM alerts a JOIN unnest(%s::text[],%s::timestamptz[]) s(pid,since) ON a.target=s.pid
            WHERE a.site_id=%s AND a.recovered_at IS NULL AND a.opened_at>=s.since
            ORDER BY a.opened_at DESC LIMIT 30""",(ids,since,SITE)).fetchall()
        wanted={w["target"] for w in data["widgets"] if w["kind"]=="control"}
        for o in outputs:
            if o["target"] in wanted:
                o["last"]=db.execute("""SELECT desired,actual,created_at,
                    CASE WHEN status IN ('queued','sent') AND expires_at<=now() THEN 'expired'
                    ELSE status END AS status FROM control_commands WHERE site_id=%s AND gateway_id=%s
                    AND channel=%s AND created_at>= %s AND label=%s AND kind=%s
                    ORDER BY created_at DESC LIMIT 1""",(SITE,o["gateway"],o["output"]["channel"],
                    o["visible_from"],o["output"]["name"],o["output"]["kind"])).fetchone()
        return dict(**data,points=points,outputs=outputs,alarms=alarms,now=db.execute("SELECT now() t").fetchone()["t"])


@manage.put("/inventory/boards/{fid}")
def save(fid:int,item:Board,actor=Depends(admin)):
    with connect() as db:
        lock(db)
        if board(db,fid)["revision"]!=item.revision:
            raise HTTPException(409,"다른 관리자가 저장했습니다. 편집을 취소하고 최신 배치를 확인하세요")
        points,outputs=catalog(db,fid)
        units={p["point_id"]:p["unit"] for p in points}
        channels={o["target"] for o in outputs}
        for w in item.widgets:
            valid=(w.target=="" if w.kind=="alarms" else w.target in channels if w.kind=="control"
                   else units.get(w.target)=="degC" if w.kind=="temperature" else w.target in units)
            if not valid:
                raise HTTPException(422,"사업장 배정과 위젯 대상을 확인하세요")
            if w.kind in ("temperature","gauge") and not -1e12<=w.low<w.high<=1e12:
                raise HTTPException(422,"표시 최솟값과 최댓값을 확인하세요")
        db.execute("""INSERT INTO facility_boards(site_id,facility_id,widgets,revision,actor)
            VALUES(%s,%s,%s,1,%s) ON CONFLICT(site_id,facility_id) DO UPDATE SET
            widgets=excluded.widgets,revision=facility_boards.revision+1,actor=excluded.actor,
            updated_at=clock_timestamp()""",(SITE,fid,Jsonb([w.model_dump() for w in item.widgets]),actor))
        log(db,"@inventory",actor,"관제 화면 저장",dict(name=str(fid),count=len(item.widgets)))
        return {"revision":item.revision+1}


@manage.post("/inventory/boards/{fid}/command")
def command(fid:int,item:RequestCommand,actor=Depends(admin)):
    with connect() as db:
        lock(db)
        data=board(db,fid)
        target=item.gateway+"/"+item.order.channel
        if item.revision!=data["revision"] or not any(
                w["kind"]=="control" and w["target"]==target for w in data["widgets"]):
            raise HTTPException(409,"관제 화면이 변경되었습니다. 다시 확인하세요")
        if not db.execute("""SELECT 1 FROM inventory_assignments a JOIN inventory_nodes z
            ON z.site_id=a.site_id AND z.id=a.zone_id WHERE a.site_id=%s
            AND z.depth=3 AND z.parent_id=%s AND a.asset=%s""",(SITE,fid,"gateway:"+item.gateway)).fetchone():
            raise HTTPException(409,"장비가 사업장에서 이동했습니다")
        return enqueue(db,item.gateway,item.order,actor)

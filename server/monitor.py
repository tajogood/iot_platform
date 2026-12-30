"""Read-only sensor health and bounded HTTP ingestion diagnostics."""
import logging
from datetime import datetime, timezone

from fastapi import HTTPException, Response
from starlette.concurrency import run_in_threadpool

from server.ingest import connect
from server.inventory import layout, asset_key
from server.registry import manage
from transport import SITE

CHANNELS = {
    "/api/v1/sensors/{pid}/push": ("direct","pid"),
    "/api/v1/gateways/{gid}/readings": ("gateway","gid"),
    "/api/v1/gateways/{gid}/heartbeat": ("heartbeat","gid"),
}


def record_rejection(channel, sender, code):
    # Only store an ID already in the inventory. Never retain request bodies or headers.
    lookup = ("SELECT 1 FROM sensor_push_keys WHERE site_id=%s AND point_id=%s"
              if channel == "direct" else
              "SELECT 1 FROM push_gateways WHERE site_id=%s AND gateway_id=%s")
    with connect() as db:
        db.execute("""INSERT INTO push_rejections(site_id,sender,channel,code)
            SELECT %s,%s,%s,%s WHERE EXISTS (""" + lookup + """)
            ON CONFLICT(site_id,sender,channel,code) DO UPDATE
            SET attempts=push_rejections.attempts+1,last_at=clock_timestamp()""",
            (SITE,sender,channel,code,SITE,sender))


async def capture(request,call_next):
    response=await call_next(request)
    path=getattr(request.scope.get("route"),"path",None)
    if request.method=="POST" and path in CHANNELS and response.status_code in (401,403,409,413,422):
        channel,param=CHANNELS[path]
        try:
            await run_in_threadpool(record_rejection,channel,request.path_params[param],response.status_code)
        except Exception:
            logging.exception("Could not record push rejection")
    return response


def health(row,now):
    if row["state"] in ("disabled","maintenance","registered"):
        return {"disabled":"사용 중지","maintenance":"점검 중","registered":"등록 대기"}[row["state"]]
    if row["enabled"] is False:
        return "장비 중지"
    threshold=max(15,3*row["period"])
    if not row["ts"]:
        return "미수신" if (now-row["since"]).total_seconds()>threshold else "수신 대기"
    if (now-row["ts"]).total_seconds()>threshold:
        return "수신 지연"
    if row["quality"]!="good":
        return "품질 확인"
    return "정상"


@manage.get("/sensors/monitor")
def monitor(response:Response,point_id:str|None=None):
    response.headers["Cache-Control"]="no-store"
    with connect() as db:
        rows=db.execute("""SELECT p.point_id,p.name,p.state,p.source,p.spec->>'unit' AS unit,
            p.spec->>'topic' AS topic, coalesce(p.spec->>'gateway_id','gw-01') AS gateway_id,
            (p.spec->>'interval_s')::int AS period,c.effective_at AS since,g.enabled,
            latest.ts,latest.received_at,latest.value,latest.quality
            FROM points p JOIN point_configs c USING(revision)
            LEFT JOIN push_gateways g ON g.site_id=p.site_id AND g.gateway_id=p.spec->>'gateway_id'
            LEFT JOIN LATERAL (SELECT ts,received_at,value,quality FROM readings
                WHERE site_id=p.site_id AND point_id=p.point_id ORDER BY ts DESC LIMIT 1) latest ON true
            WHERE p.site_id=%s ORDER BY p.name""",(SITE,)).fetchall()
        now=datetime.now(timezone.utc)
        nodes,placements=layout(db)
        for row in rows:
            row["health"]=health(row,now)
            key=asset_key(row["gateway_id"],row["point_id"])
            row["zone_id"]=placements.get(key,{}).get("zone_id")
        history=[]
        if point_id:
            if not any(r["point_id"]==point_id for r in rows):
                raise HTTPException(404,"센서를 찾을 수 없습니다")
            history=db.execute("""SELECT ts,received_at,value,quality FROM readings
                WHERE site_id=%s AND point_id=%s ORDER BY ts DESC LIMIT 60""",(SITE,point_id)).fetchall()
        errors=db.execute("""SELECT sender,channel,code,attempts,last_at FROM push_rejections
            WHERE site_id=%s ORDER BY last_at DESC LIMIT 100""",(SITE,)).fetchall()
    from server.external_mqtt import subscriber
    return dict(nodes=nodes,mqtt=subscriber.describe(),now=now,points=rows,history=history,errors=errors,selected=point_id)


@manage.get("/sensors/diagnostics")
def diagnostics(response: Response, point_id: str | None = None, gateway_id: str | None = None):
    """One device at a time. Exclude payloads, keys and arbitrary event details."""
    from transport import GATEWAY
    response.headers["Cache-Control"] = "no-store"
    if not (point_id or gateway_id):
        raise HTTPException(422, "장비를 선택하세요")
    with connect() as db:
        point = None
        if point_id:
            point = db.execute("""SELECT point_id,name,state,source,spec FROM points
                WHERE site_id=%s AND point_id=%s""", (SITE, point_id)).fetchone()
            if not point or (gateway_id and point["spec"].get("gateway_id", GATEWAY) != gateway_id):
                raise HTTPException(404, "센서 연결 정보를 새로고침하세요")
        if gateway_id and gateway_id != GATEWAY:
            if not db.execute("SELECT 1 FROM push_gateways WHERE site_id=%s AND gateway_id=%s",
                              (SITE, gateway_id)).fetchone():
                raise HTTPException(404, "게이트웨이를 찾을 수 없습니다")
        gid = gateway_id or point["spec"].get("gateway_id", GATEWAY)
        history = []
        if point:
            history = db.execute("""SELECT ts,received_at,value,quality FROM readings
                WHERE site_id=%s AND point_id=%s ORDER BY ts DESC LIMIT 60""",
                (SITE, point_id)).fetchall()
        sender = point_id if gid == "_direct" else gid
        channels = ["direct"] if gid == "_direct" else ["gateway", "heartbeat"]
        errors = db.execute("""SELECT sender,channel,code,attempts,last_at FROM push_rejections
            WHERE site_id=%s AND sender=%s AND channel=ANY(%s) ORDER BY last_at DESC LIMIT 20""",
            (SITE, sender, channels)).fetchall()
        ids = ([point_id] if point_id else []) + ([gateway_id] if gateway_id else [])
        alerts = db.execute("""SELECT target,title,opened_at,recovered_at FROM alerts
            WHERE site_id=%s AND target=ANY(%s) ORDER BY opened_at DESC LIMIT 30""",
            (SITE, ids)).fetchall()
        keys = ([point_id] if point_id else []) + (["gateway:"+gateway_id] if gateway_id else [])
        events = db.execute("""SELECT point_id,actor,kind,happened_at FROM device_history
            WHERE site_id=%s AND point_id=ANY(%s) ORDER BY id DESC LIMIT 30""",
            (SITE, keys)).fetchall()
    broker_error = None
    if gid == "_mqtt":
        from server.external_mqtt import subscriber
        broker_error = subscriber.describe()["errors"].get(point["spec"].get("topic"))
    return dict(point=point, history=history, errors=errors, alerts=alerts, events=events,
                broker_error=broker_error, now=datetime.now(timezone.utc))

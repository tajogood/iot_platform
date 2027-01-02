from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, Depends
import asyncio
from server.registry import manage, views, seed, distribute
from server.quality import monitor
from server.gateways import inbound
from server.direct import direct
from server.external_mqtt import subscriber
from server.monitor import capture
from server.customers import customers
from server.staff import staff
from server import fleet, alerts, rules, reports, advice, ops, spreadsheets, discovery, controls, automation, boards, profiles
from server.history import router, require_key
from server.rollups import worker
from fastapi.staticfiles import StaticFiles
from transport import DATA, STATUS, POINT, SITE, GATEWAY, start
from server.ingest import Receiver, connect


@asynccontextmanager
async def lifespan(app):
    with connect() as db:
        db.execute(Path("db/init.sql").read_text())
        seed(db)
    receiver = Receiver()
    client = start("server", (DATA, STATUS), receiver)
    app.state.mqtt = client
    field = asyncio.create_task(subscriber.run())
    rollout = asyncio.create_task(fleet.worker())
    watcher = asyncio.create_task(ops.watch())
    engine = asyncio.create_task(rules.worker())
    mailer = asyncio.create_task(alerts.worker())
    quality = asyncio.create_task(monitor())
    dispatch = asyncio.create_task(distribute(client))
    task = asyncio.create_task(worker())
    try:
        yield
    finally:
        discovery.scanner.stop()
        field.cancel()
        rollout.cancel()
        watcher.cancel()
        engine.cancel()
        mailer.cancel()
        quality.cancel()
        dispatch.cancel()
        task.cancel()
        await asyncio.gather(field,rollout,watcher,engine,mailer,quality,dispatch,task, return_exceptions=True)
        client.disconnect()
        client.loop_stop()
        if receiver.db:
            receiver.db.close()


app = FastAPI(title="미디어아트관 모의 전력계", lifespan=lifespan)


@router.get("/platform")
def platform():
    state=ops.status()
    return dict(**state,messages=[ops.LABELS.get(k,"감시 시작 대기 또는 응답 지연") for k in state["problems"]])


@router.get("/current")
def current():
    with connect() as db:
        rows = db.execute("SELECT ts AT TIME ZONE 'UTC' AS utc, value, quality,corrected FROM effective_readings "
                          "WHERE site_id=%s AND point_id=%s ORDER BY ts DESC LIMIT 60",
                          (SITE, POINT)).fetchall()
    return {"site_id": SITE, "point_id": POINT, "unit": "kW", "simulated": True,
            "readings": [dict(ts=r["utc"].isoformat()+"Z", value=r["value"],
                              quality=r["quality"],corrected=r["corrected"]) for r in reversed(rows)]}


@router.get("/gateways/gw-01")
def status():
    with connect() as db:
        return db.execute("""
            SELECT body, received_at, now()-received_at > interval '125 seconds' AS offline,
                   extract(epoch FROM received_at-(body->>'sent_at')::timestamptz) AS apparent_lag_s
            FROM gateway_status WHERE site_id=%s AND gateway_id=%s
            ORDER BY received_at DESC LIMIT 1""", (SITE, GATEWAY)).fetchone() or {"offline": True}


@router.get("/points")
def points():
    from transport import TEMP, CONTACT, ENERGY
    with connect() as db:
        rows=db.execute("""
            SELECT p.point_id,p.name,p.spec->>'unit' AS unit,p.spec->>'interval_s' AS period,r.ts,r.value,r.quality,r.corrected,p.state FROM points p
            LEFT JOIN LATERAL (SELECT ts,value,quality,corrected FROM effective_readings
               WHERE site_id=p.site_id AND point_id=p.point_id ORDER BY ts DESC LIMIT 1) r ON true
            WHERE p.site_id=%s ORDER BY array_position(%s::text[],p.point_id),p.point_id""",
            (SITE,[POINT,TEMP,CONTACT,ENERGY])).fetchall()
        return [r if r["ts"] else None for r in rows]


app.middleware("http")(ops.protect)
app.middleware("http")(capture)
app.get("/healthz",include_in_schema=False)(ops.health)
app.include_router(manage)
app.include_router(customers)
app.include_router(staff)
app.include_router(inbound)
app.include_router(direct)
app.include_router(profiles.devices)
app.include_router(views, prefix="/api/v1", dependencies=[Depends(require_key)])
app.include_router(router, prefix="/api/v1", dependencies=[Depends(require_key)])
# Local console is only exposed via the loopback-bound demo service.
app.include_router(router, prefix="/local", include_in_schema=False)
app.mount("/", StaticFiles(directory="web/dist", html=True))

from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, Depends
import asyncio
from server.history import router, require_key
from server.rollups import worker
from fastapi.staticfiles import StaticFiles
from transport import DATA, STATUS, POINT, SITE, GATEWAY, start
from server.ingest import Receiver, connect


@asynccontextmanager
async def lifespan(app):
    with connect() as db:
        db.execute(Path("db/init.sql").read_text())
    receiver = Receiver()
    client = start("server", (DATA, STATUS), receiver)
    task = asyncio.create_task(worker())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        client.disconnect()
        client.loop_stop()
        if receiver.db:
            receiver.db.close()


app = FastAPI(title="미디어아트관 모의 전력계", lifespan=lifespan)


@router.get("/current")
def current():
    with connect() as db:
        rows = db.execute("SELECT ts AT TIME ZONE 'UTC' AS utc, value, quality FROM readings "
                          "WHERE site_id=%s AND point_id=%s ORDER BY ts DESC LIMIT 60",
                          (SITE, POINT)).fetchall()
    return {"site_id": SITE, "point_id": POINT, "unit": "kW", "simulated": True,
            "readings": [dict(ts=r["utc"].isoformat()+"Z", value=r["value"],
                              quality=r["quality"]) for r in reversed(rows)]}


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
        return [db.execute("SELECT point_id, ts, value, quality FROM readings WHERE "
                           "site_id=%s AND point_id=%s ORDER BY ts DESC LIMIT 1",
                           (SITE, point)).fetchone() for point in (POINT, TEMP, CONTACT, ENERGY)]


app.include_router(router, prefix="/api/v1", dependencies=[Depends(require_key)])
# Local console is only exposed via the loopback-bound demo service.
app.include_router(router, prefix="/local", include_in_schema=False)
app.mount("/", StaticFiles(directory="web/dist", html=True))

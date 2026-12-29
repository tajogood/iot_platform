from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from transport import DATA, STATUS, POINT, SITE, GATEWAY, start
from server.ingest import Receiver, connect


@asynccontextmanager
async def lifespan(app):
    with connect() as db:
        db.execute(Path("db/init.sql").read_text())
    receiver = Receiver()
    client = start("server", (DATA, STATUS), receiver)
    try:
        yield
    finally:
        client.disconnect()
        client.loop_stop()
        if receiver.db:
            receiver.db.close()


app = FastAPI(title="미디어아트관 모의 전력계", lifespan=lifespan)


@app.get("/api/v1/current")
def current():
    with connect() as db:
        rows = db.execute("SELECT ts AT TIME ZONE 'UTC' AS utc, value, quality FROM readings "
                          "WHERE site_id=%s AND point_id=%s ORDER BY ts DESC LIMIT 60",
                          (SITE, POINT)).fetchall()
    return {"site_id": SITE, "point_id": POINT, "unit": "kW", "simulated": True,
            "readings": [dict(ts=r["utc"].isoformat()+"Z", value=r["value"],
                              quality=r["quality"]) for r in reversed(rows)]}


@app.get("/api/v1/gateways/gw-01")
def status():
    with connect() as db:
        return db.execute("""
            SELECT body, received_at, now()-received_at > interval '125 seconds' AS offline,
                   extract(epoch FROM received_at-(body->>'sent_at')::timestamptz) AS apparent_lag_s
            FROM gateway_status WHERE site_id=%s AND gateway_id=%s
            ORDER BY received_at DESC LIMIT 1""", (SITE, GATEWAY)).fetchone() or {"offline": True}


@app.get("/api/v1/points")
def points():
    from transport import TEMP, CONTACT
    with connect() as db:
        return [db.execute("SELECT point_id, ts, value, quality FROM readings WHERE "
                           "site_id=%s AND point_id=%s ORDER BY ts DESC LIMIT 1",
                           (SITE, point)).fetchone() for point in (POINT, TEMP, CONTACT)]


app.mount("/", StaticFiles(directory="web/dist", html=True))

import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from uuid import UUID

import psycopg
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from psycopg.rows import dict_row
from pydantic import AwareDatetime, BaseModel, ConfigDict, ValidationError

from transport import ACK, DATA, GATEWAY, POINT, SITE, start


class Reading(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    point_id: Literal[POINT]
    ts: AwareDatetime
    value: float | None
    quality: Literal["good", "comm_error"]


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: Literal[1]
    gateway_id: Literal[GATEWAY]
    message_id: UUID
    sent_at: AwareDatetime
    readings: tuple[Reading]


def connect():
    return psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=3, row_factory=dict_row)


def receive(client, userdata, packet):
    try:
        msg = Message.model_validate_json(packet.payload)
        r = msg.readings[0]
        if (r.value is None) != (r.quality == "comm_error"):
            raise ValueError("품질과 값 불일치")
        with connect() as db:
            db.execute("INSERT INTO readings(site_id,point_id,ts,message_id,value,quality) "
                       "VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                       (SITE, POINT, r.ts, msg.message_id, r.value, r.quality))
            saved = db.execute("SELECT message_id,value,quality FROM readings "
                               "WHERE site_id=%s AND point_id=%s AND ts=%s",
                               (SITE, POINT, r.ts)).fetchone()
            if saved != dict(message_id=msg.message_id, value=r.value, quality=r.quality):
                raise ValueError("기존 자료와 충돌")
        client.publish(ACK, json.dumps(dict(schema_version=1, message_id=str(msg.message_id))), qos=1)
    except (ValidationError, ValueError, psycopg.Error):
        logging.exception("저장 확인 보류")


@asynccontextmanager
async def lifespan(app):
    with connect() as db:
        db.execute(Path("db/init.sql").read_text())
    client = start("server", DATA, receive)
    try:
        yield
    finally:
        client.disconnect()
        client.loop_stop()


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


app.mount("/", StaticFiles(directory="web/dist", html=True))

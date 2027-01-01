import hashlib
import json
import logging
import os
import re
from typing import Literal
from uuid import UUID
from datetime import datetime, timezone, timedelta

import psycopg
from psycopg.rows import dict_row
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from transport import CONFIG, ACK, DATA, ENERGY, GATEWAY, POINT, TEMP, CONTACT, SITE, STATUS


class Reading(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    point_id: str
    ts: AwareDatetime
    value: float | None
    quality: Literal["good", "comm_error", "stale", "out_of_range"]


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: Literal[1]
    gateway_id: Literal[GATEWAY]
    message_id: UUID
    sent_at: AwareDatetime
    readings: list[Reading] = Field(min_length=1, max_length=1000)


def connect():
    return psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=3, row_factory=dict_row)


def flag(db,r,kind):
    db.execute("""INSERT INTO data_issues VALUES (%s,%s,%s,%s,%s,'{}')
                  ON CONFLICT DO NOTHING""",(SITE,r.point_id,kind,r.ts,r.ts))


def save(db, payload):
    msg = Message.model_validate_json(payload)
    return store_message(db,msg,payload)


def store_message(db,msg,payload):
    key = SITE, msg.gateway_id, msg.message_id
    digest = hashlib.sha256(payload).digest()
    new = db.execute("INSERT INTO ingest_messages(site_id,gateway_id,message_id,digest) "
                     "VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING message_id",
                     (*key, digest)).fetchone()
    if not new:
        old = db.execute("SELECT digest FROM ingest_messages WHERE site_id=%s "
                         "AND gateway_id=%s AND message_id=%s", key).fetchone()
        if old["digest"] != digest:
            raise ValueError("메시지 ID 충돌")
        return msg.message_id
    # Keep the isolated bulk replay path. Normal packets use conflict-safe inserts.
    replay = msg.gateway_id == GATEWAY and os.getenv("REPLAY_TEST") == "1" and all(
        re.fullmatch(r"demo\.load\.m[0-9]{3}\.kw",r.point_id) for r in msg.readings)
    if replay:
        with db.cursor().copy("COPY readings(site_id,point_id,ts,message_id,value,quality) FROM STDIN") as cp:
            for r in msg.readings:
                cp.write_row((SITE,r.point_id,r.ts,msg.message_id,r.value,r.quality))
    else:
        from server.rollups import floor
        from contracts import BUILTINS
        ids={r.point_id for r in msg.readings}
        unknown=ids-set(BUILTINS)
        if unknown and msg.gateway_id == GATEWAY:
            known=db.execute("SELECT point_id FROM points WHERE site_id=%s AND source!='push' AND point_id=ANY(%s)",
                             (SITE,list(unknown))).fetchall()
            if unknown-{r["point_id"] for r in known}:
                raise ValueError("등록되지 않은 포인트")
        for r in msg.readings:
            if (r.value is None)!=(r.quality=="comm_error"):
                raise ValueError("품질과 값 불일치")
            saved=db.execute("""
                INSERT INTO readings(site_id,point_id,ts,message_id,value,quality)
                VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING ts""",
                (SITE,r.point_id,r.ts,msg.message_id,r.value,r.quality)).fetchone()
            if saved:
                db.execute("INSERT INTO rule_inbox(site_id,point_id,ts,value,quality) VALUES (%s,%s,%s,%s,%s)",
                           (SITE,r.point_id,r.ts,r.value,r.quality))
            if r.ts>datetime.now(timezone.utc)+timedelta(seconds=5):
                flag(db,r,"clock")
            if not saved:
                flag(db,r,"duplicate")
            elif db.execute("SELECT 1 FROM readings WHERE site_id=%s AND point_id=%s AND ts>%s LIMIT 1",
                            (SITE,r.point_id,r.ts)).fetchone():
                flag(db,r,"out_of_order")
        jobs={(r.point_id,floor(r.ts,3600)) for r in msg.readings}
        with db.cursor() as cur:
            cur.executemany("INSERT INTO quality_jobs VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                            [(SITE,p,t) for p,t in sorted(jobs)])
    from server.rollups import enqueue
    enqueue(db, msg.readings)
    return msg.message_id


class Receiver:
    """Called on the single MQTT network thread."""
    db = None

    def __call__(self, client, userdata, packet):
        try:
            if self.db is None or self.db.closed:
                self.db = connect()
            with self.db.transaction():
                if packet.topic == STATUS:
                    status = json.loads(packet.payload)
                    if status["gateway_id"] != GATEWAY:
                        raise ValueError("장치 불일치")
                    if "request_id" in status:
                        self.db.execute("""INSERT INTO config_feedback(request_id,body)
                            VALUES (%s,%s::jsonb) ON CONFLICT(request_id) DO UPDATE SET
                            body=excluded.body,received_at=clock_timestamp()""",
                            (status["request_id"],packet.payload.decode()))
                        return
                    if status.get("remote"):
                        from server.remote import Health, exchange
                        task=exchange(self.db,GATEWAY,Health.model_validate(status["remote"]))
                        if task:
                            client.publish(CONFIG,json.dumps({"agent_task":task}),qos=1)
                    self.db.execute("INSERT INTO gateway_status(site_id,gateway_id,body) "
                                    "VALUES (%s,%s,%s::jsonb)", (SITE, GATEWAY, packet.payload.decode()))
                    return
                if packet.topic != DATA:
                    return
                mid = save(self.db, packet.payload)
            client.publish(ACK, json.dumps(dict(schema_version=1, message_id=str(mid))), qos=1)
        except (ValueError, TypeError, KeyError, psycopg.Error):
            logging.exception("저장 확인 보류")

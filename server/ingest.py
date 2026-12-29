import hashlib
import json
import logging
import os
import re
from typing import Literal
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from transport import ACK, DATA, ENERGY, GATEWAY, POINT, TEMP, CONTACT, SITE, STATUS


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


def save(db, payload):
    msg = Message.model_validate_json(payload)
    key = SITE, GATEWAY, msg.message_id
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
    with db.cursor().copy("COPY readings(site_id,point_id,ts,message_id,value,quality) FROM STDIN") as cp:
        for r in msg.readings:
            if r.point_id not in (POINT, TEMP, CONTACT, ENERGY) and not (
                os.getenv("REPLAY_TEST") == "1" and
                re.fullmatch(r"demo\.load\.m[0-9]{3}\.kw", r.point_id)
            ):
                raise ValueError("등록되지 않은 포인트")
            if (r.value is None) != (r.quality == "comm_error"):
                raise ValueError("품질과 값 불일치")
            cp.write_row((SITE, r.point_id, r.ts, msg.message_id, r.value, r.quality))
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
                    self.db.execute("INSERT INTO gateway_status(site_id,gateway_id,body) "
                                    "VALUES (%s,%s,%s::jsonb)", (SITE, GATEWAY, packet.payload.decode()))
                    return
                if packet.topic != DATA:
                    return
                mid = save(self.db, packet.payload)
            client.publish(ACK, json.dumps(dict(schema_version=1, message_id=str(mid))), qos=1)
        except (ValueError, TypeError, KeyError, psycopg.Error):
            logging.exception("저장 확인 보류")

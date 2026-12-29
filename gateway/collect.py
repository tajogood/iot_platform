import json
import logging
import os
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from queue import Queue, Empty

from pymodbus.client import ModbusTcpClient
from pymodbus.exceptions import ModbusException
from transport import ACK, DATA, GATEWAY, POINT, start


def sample(meter):
    ts = datetime.now(timezone.utc).isoformat()
    value = None
    try:
        response = meter.read_input_registers(0, count=1, device_id=1)
        if not response.isError() and len(response.registers) == 1:
            value = response.registers[0] / 100
    except (OSError, ModbusException):
        logging.exception("전력계 통신 실패")
        meter.close()
    return dict(point_id=POINT, ts=ts, value=value,
                quality="comm_error" if value is None else "good")


def accept_ack(payload, expected):
    try:
        return json.loads(payload) == {"schema_version": 1, "message_id": expected}
    except (ValueError, UnicodeError):
        return False


def run():
    db = sqlite3.connect("state/outbox.db")
    db.execute("CREATE TABLE IF NOT EXISTS pending(id TEXT UNIQUE, body TEXT NOT NULL)")
    replies = Queue()
    mqtt = start(GATEWAY, ACK, lambda c, u, m: replies.put(m.payload))
    meter = ModbusTcpClient(os.getenv("MODBUS_HOST", "meter"), port=15020,
                            timeout=0.6, retries=0)
    due = retry = 0
    while True:
        now = time.monotonic()
        if now >= due:
            due = now + 1
            reading = sample(meter)
            mid = str(uuid.uuid4())
            body = dict(schema_version=1, gateway_id=GATEWAY, message_id=mid,
                        sent_at=datetime.now(timezone.utc).isoformat(), readings=[reading])
            with db:
                db.execute("INSERT INTO pending VALUES (?,?)", (mid, json.dumps(body)))
        first = db.execute("SELECT id,body FROM pending ORDER BY rowid LIMIT 1").fetchone()
        if first and mqtt.is_connected() and now >= retry:
            mqtt.publish(DATA, first[1], qos=1)
            retry = now + 2
        try:
            payload = replies.get(timeout=0.05)
        except Empty:
            continue
        if first and accept_ack(payload, first[0]):
            with db:
                db.execute("DELETE FROM pending WHERE id=?", (first[0],))
            retry = 0


if __name__ == "__main__":
    run()

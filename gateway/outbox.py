import json
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from queue import Queue, Empty

from transport import GATEWAY, DATA


def utc():
    return datetime.now(timezone.utc).isoformat()


def accept_ack(payload, expected):
    try:
        return json.loads(payload) == {"schema_version": 1, "message_id": expected}
    except (ValueError, UnicodeError):
        return False


class Outbox:
    def __init__(self, path):
        self.db = sqlite3.connect(path, timeout=10)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("CREATE TABLE IF NOT EXISTS pending(id TEXT UNIQUE, body TEXT NOT NULL)")
        self.replies = Queue()

    def add(self, readings):
        mid = str(uuid.uuid4())
        body = dict(schema_version=1, gateway_id=GATEWAY, message_id=mid,
                    sent_at=utc(), readings=readings)
        with self.db:
            self.db.execute("INSERT INTO pending VALUES (?,?)",
                            (mid, json.dumps(body, separators=(",", ":"), allow_nan=False)))
        return mid

    def count(self):
        return self.db.execute("SELECT count(*) FROM pending").fetchone()[0]

    def deliver(self, client, timeout=2):
        row = self.db.execute("SELECT id,body FROM pending ORDER BY rowid LIMIT 1").fetchone()
        if not row or not client.is_connected():
            return False
        mid, body = row
        if client.publish(DATA, body, qos=1).rc != 0:
            return False
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                payload = self.replies.get(timeout=max(0, end-time.monotonic()))
            except Empty:
                break
            if accept_ack(payload, mid):
                with self.db:
                    self.db.execute("DELETE FROM pending WHERE id=?", (mid,))
                return True
        return False

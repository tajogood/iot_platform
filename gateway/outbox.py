"""Durable delivery. One sender, any number of local producers per queue."""
import json
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from queue import Queue, Empty

from gateway import local
from transport import GATEWAY, DATA


def utc():
    return datetime.now(timezone.utc).isoformat()


def ack_id(payload):
    try:
        obj = json.loads(payload)
        if (isinstance(obj, dict) and set(obj) == {"schema_version", "message_id"}
                and type(obj["schema_version"]) is int and obj["schema_version"] == 1
                and isinstance(obj["message_id"], str)):
            return obj["message_id"]
    except (ValueError, TypeError, UnicodeError):
        pass
    return None


def accept_ack(payload, expected):
    return expected is not None and ack_id(payload) == expected


class Outbox:
    def __init__(self, path, http_gateway=None):
        self.db = sqlite3.connect(path, timeout=10)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.http_gateway = http_gateway
        self.replies = Queue()
        # Upgrade in place. Never reserialize legacy payloads (server hashes bytes).
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.db.execute("CREATE TABLE IF NOT EXISTS pending(id TEXT UNIQUE, body TEXT NOT NULL)")
            self.db.execute("CREATE TABLE IF NOT EXISTS queue_owner(owner TEXT NOT NULL)")
            if http_gateway:
                local.schema(self.db)
            owner = "http:"+http_gateway if http_gateway else "mqtt:"+GATEWAY
            prior = self.db.execute("SELECT owner FROM queue_owner").fetchone()
            if not prior:
                if http_gateway and self.count():
                    raise ValueError("기존 MQTT 대기열을 HTTP에 사용할 수 없습니다")
                self.db.execute("INSERT INTO queue_owner VALUES(?)", (owner,))
            elif prior[0] != owner:
                raise ValueError("다른 게이트웨이의 전송 대기열입니다")
            columns = {r[1] for r in self.db.execute("PRAGMA table_info(pending)")}
            if "due" not in columns:
                self.db.execute("ALTER TABLE pending ADD COLUMN due REAL DEFAULT 0")
                self.db.execute("ALTER TABLE pending ADD COLUMN attempts INTEGER DEFAULT 0")
                self.db.execute("ALTER TABLE pending ADD COLUMN reason TEXT")
                self.db.execute("ALTER TABLE pending ADD COLUMN queued REAL DEFAULT 0")
                self.db.execute("UPDATE pending SET queued=?", (time.time(),))
            self.db.execute("CREATE INDEX IF NOT EXISTS pending_due ON pending(due)")
            self.db.execute("CREATE TABLE IF NOT EXISTS delivery_stats(last_ack TEXT, recovered INTEGER)")
            self.db.execute("INSERT INTO delivery_stats SELECT NULL,0 WHERE NOT EXISTS (SELECT 1 FROM delivery_stats)")
            # Bound delays after a wall-clock correction or reboot.
            self.db.execute("UPDATE pending SET due=0 WHERE due>?", (time.time()+301,))

    def add(self, readings):
        with self.db:
            return self._insert(readings)

    def add_individual(self, readings):
        """One durable commit per poll block, retaining per-point delivery and retry."""
        with self.db:
            for reading in readings:
                self._insert([reading])

    def _insert(self, readings):
        mid = str(uuid.uuid4())
        if self.http_gateway:
            if not 1 <= len(readings) <= 100:
                raise ValueError("HTTP 묶음은 1~100개입니다")
            body = dict(message_id=mid, gateway_id=self.http_gateway, readings=readings)
            if any("_generation" in r for r in readings):
                generations={r.get("_generation") for r in readings}
                if len(generations)!=1 or None in generations:
                    raise ValueError("수집 권한이 서로 다른 데이터입니다")
                body["generation"]=generations.pop()
                body["readings"]=[{k:v for k,v in r.items() if k!="_generation"} for r in readings]
        else:
            body = dict(schema_version=1, gateway_id=GATEWAY, message_id=mid,
                        sent_at=utc(), readings=readings)
        now = time.time()
        self.db.execute("INSERT INTO pending(id,body,due,queued) VALUES (?,?,?,?)",
                        (mid, json.dumps(body, separators=(",", ":"), allow_nan=False), now, now))
        if self.http_gateway:
            for reading in readings:
                local.sample(self.db,reading)
        return mid

    def count(self):
        return self.db.execute("SELECT count(*) FROM pending").fetchone()[0]

    def stats(self):
        n, retry, held, oldest = self.db.execute("""SELECT count(*),
            count(CASE WHEN attempts>0 AND due IS NOT NULL THEN 1 END),
            count(CASE WHEN due IS NULL THEN 1 END),min(queued) FROM pending""").fetchone()
        last, recovered = self.db.execute("SELECT * FROM delivery_stats").fetchone()
        return dict(pending=n, retrying=retry, held=held, recovered=recovered,
                    oldest_s=max(0,int(time.time()-oldest)) if oldest else 0, last_ack=last)

    def next_due(self):
        now = time.time()
        return self.db.execute("""SELECT id,body,attempts FROM pending
            WHERE due<=? ORDER BY due,rowid LIMIT 1""", (now,)).fetchone()

    def failed(self, mid, attempts, reason, hold=False):
        due = None if hold else time.time()+min(300, 2**min(9,attempts))
        with self.db:
            self.db.execute("UPDATE pending SET attempts=attempts+1,due=?,reason=? WHERE id=?",
                            (due,reason,mid))
            if self.http_gateway and (hold or attempts==0):
                local.log(self.db,"queue",mid[:8]+" · "+reason)

    def confirmed(self, mid, late=False):
        with self.db:
            row = self.db.execute("DELETE FROM pending WHERE id=? AND attempts>=? RETURNING attempts",
                                  (mid,int(late))).fetchone()
            if row:
                if self.http_gateway and row[0]:
                    local.log(self.db,"queue",mid[:8]+" · 재전송 성공")
                self.db.execute("UPDATE delivery_stats SET last_ack=?,recovered=recovered+?",
                                (utc(),int(row[0]>0)))

    def deliver(self, client, timeout=2):
        if self.http_gateway:
            raise ValueError("HTTP 전용 대기열입니다")
        # A late ACK can only remove a previously attempted message.
        for _ in range(100):
            try:
                mid = ack_id(self.replies.get_nowait())
            except Empty:
                break
            if mid:
                self.confirmed(mid, late=True)
        if not client.is_connected():
            return False
        row = self.next_due()
        if not row:
            return False
        mid, body, attempts = row
        try:
            if client.publish(DATA, body, qos=1).rc != 0:
                self.failed(mid, attempts, "publish")
                return False
        except (OSError, ValueError, RuntimeError):
            self.failed(mid, attempts, "publish")
            return False
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                received = ack_id(self.replies.get(timeout=max(0, end-time.monotonic())))
            except Empty:
                break
            if received == mid:
                self.confirmed(mid)
                return True
            if received:
                self.confirmed(received, late=True)
        self.failed(mid, attempts, "ack_timeout")
        return False

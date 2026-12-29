"""Run only with an isolated test DB and broker. python -m tests.replay"""
import os
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from gateway.outbox import Outbox
from server.ingest import Receiver, connect
from transport import ACK, DATA, GATEWAY, start


def run(path):
    assert os.environ.get("REPLAY_TEST") == "1"
    with connect() as db:
        db.execute(Path("db/init.sql").read_text())
        assert db.execute("SELECT count(*) AS n FROM readings").fetchone()["n"] == 0
    begin = datetime(2026, 1, 1, tzinfo=timezone.utc)
    box = Outbox(path)
    for minute in range(10080):
        ts = (begin + timedelta(minutes=minute)).isoformat()
        box.add([dict(point_id=f"demo.load.m{i:03}.kw", ts=ts, value=minute*1000+i,
                      quality="good") for i in range(1000)])
        if minute % 1000 == 0:
            print("offline", minute)
    box.db.close()
    box = Outbox(path)
    assert box.count() == 10080
    print("offline bytes", Path(path).stat().st_size)
    receiver = Receiver()
    server = start("server", DATA, receiver)
    dropped = []

    def ack(c, u, m):
        if not dropped:
            dropped.append(m.payload)
        else:
            box.replies.put(m.payload)

    gw = start(GATEWAY, ACK, ack)
    started = time.monotonic()
    n = 0
    while n < 10080:
        if box.deliver(gw):
            n += 1
            if n % 500 == 0:
                print("replayed", n, round(time.monotonic()-started, 1))
        else:
            time.sleep(0.05)
        assert time.monotonic()-started < 1800
    assert dropped and box.count() == 0
    for c in (gw, server):
        c.disconnect()
        c.loop_stop()
    print("elapsed", time.monotonic()-started)
    # Unique (site, point, ts) + exact count + membership in the finite expected set.
    with connect() as db:
        row = db.execute("""
          WITH checked AS (
            SELECT *, extract(epoch from (ts - timestamptz '2026-01-01 00:00:00+00'))::bigint AS s
            FROM readings
          )
          SELECT count(*) AS total, count(*) FILTER (WHERE
            site_id='demo' AND quality='good' AND ts=date_trunc('minute',ts)
            AND s BETWEEN 0 AND 604740 AND s%60=0
            AND value=(s/60)*1000+substring(point_id,12,3)::integer) AS valid
          FROM checked""").fetchone()
        print(row)
        assert row == dict(total=10080000, valid=10080000)
        assert db.execute("SELECT count(*) n FROM ingest_messages").fetchone()["n"] == 10080
    box.db.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        run(Path(folder)/"queue.db")

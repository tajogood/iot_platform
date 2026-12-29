"""Dedicated broker & empty DB only. Run from the repository root."""
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from gateway.outbox import Outbox
from server.ingest import connect
from transport import ACK, GATEWAY, start


def run(directory):
    assert os.getenv("REPLAY_TEST") == "1"
    box = Outbox(Path(directory)/"load.db")
    with connect() as db:
        assert db.execute("SELECT count(*) n FROM readings").fetchone()["n"] == 0
    gw = start(GATEWAY, ACK, lambda c,u,m: box.replies.put(m.payload))
    try:
        begin = time.monotonic()
        for i in range(4):
            time.sleep(max(0, begin + 60*i-time.monotonic()))
            sent = time.monotonic()
            ts = datetime.now(timezone.utc).isoformat()
            box.add([dict(point_id=f"demo.load.m{n:03}.kw",ts=ts,value=n+i,quality="good")
                     for n in range(1000)])
            while not box.deliver(gw):
                assert time.monotonic()-sent < 60
                time.sleep(.05)
            elapsed = time.monotonic()-sent
            assert elapsed < 60 and box.count()==0
            print(f"minute {i} / ACK {elapsed:.3f}s / pending {box.count()}")
            for _ in range(150):
                with connect() as db:
                    row = db.execute("SELECT sum(n) n, sum(total) v FROM readings_15m").fetchone()
                if row["n"] == 1000*(i+1):
                    break
                time.sleep(.2)
            assert row["n"] == (i+1)*1000 and row["v"] == (i+1)*499500 + i*(i+1)*500
            print(f"rolled up {row['n']} / {time.monotonic()-sent:.3f}s")
    finally:
        gw.disconnect()
        gw.loop_stop()
        box.db.close()


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        run(tmp)

"""Isolated local integration test. Requires an empty demo DB and private broker."""
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from server.ingest import connect


def wait_for(predicate, seconds=15):
    limit = time.monotonic() + seconds
    while time.monotonic() < limit:
        result = predicate()
        if result:
            return result
        time.sleep(.25)
    raise AssertionError(predicate)


def run(folder):
    processes = []
    root = Path.cwd()
    folder = Path(folder)
    (folder/"state").mkdir()
    (folder/"certs").symlink_to(root/"certs", target_is_directory=True)
    env = dict(os.environ, PYTHONPATH=str(root)+os.pathsep+os.environ.get("PYTHONPATH", ""),
               POINTS=str(root/"gateway/points.csv"), MODBUS_HOST="127.0.0.1", MQTT_HOST="localhost")

    def launch(*args, cwd=root):
        p = subprocess.Popen(args, cwd=cwd, env=env)
        processes.append(p)
        return p

    def queue():
        with sqlite3.connect(folder/"state/outbox.db") as q:
            return [r[0] for r in q.execute("SELECT id FROM pending ORDER BY rowid")]

    def query(sql, args=()):
        with connect() as db:
            return db.execute(sql, args or None).fetchone()["n"]

    def broker():
        return launch("mosquitto", "-c", os.environ["MOSQUITTO_CONFIG"])

    def gateway():
        return launch(sys.executable, "-m", "gateway.collect", cwd=folder)

    try:
        with connect() as db:
            db.execute(Path("db/init.sql").read_text())
            assert not db.execute("SELECT 1 FROM readings LIMIT 1").fetchone()
        mq = broker()
        launch(sys.executable, "-m", "simulator.meter")
        bac = launch(sys.executable, "-m", "simulator.temperature")
        launch(sys.executable, "-m", "uvicorn", "server.api:app", "--port", "18000")
        gw = gateway()
        wait_for(lambda: query("SELECT count(*) n FROM readings") >= 5)
        mq.terminate()
        mq.wait(5)
        time.sleep(5)
        gw.kill()
        gw.wait(5)
        backlog = queue()
        assert len(backlog) >= 5
        print("pending at forced stop", len(backlog))
        gateway()
        wait_for(lambda: len(queue()) >= len(backlog)+3)
        backlog = queue()
        print("pending after restart", len(backlog))
        broker()
        wait_for(lambda: query("SELECT count(*) n FROM readings WHERE message_id=ANY(%s::uuid[])",
                               (backlog,)) == len(backlog), 30)
        wait_for(lambda: not queue())
        ordered = query("SELECT array_agg(message_id::text ORDER BY received_at) n "
                        "FROM ingest_messages WHERE message_id=ANY(%s::uuid[])", (backlog,))
        assert ordered == backlog
        print("all queued messages recovered in order", len(ordered))
        bac.terminate()
        bac.wait(5)
        wait_for(lambda: query("SELECT count(*) n FROM readings WHERE point_id LIKE '%.temp_c' "
                               "AND quality='comm_error' AND value IS NULL"))
        wait_for(lambda: query("SELECT count(*) n FROM readings WHERE point_id LIKE '%.power_kw' "
                               "AND quality='good' AND ts>(SELECT min(ts) FROM readings "
                               "WHERE quality='comm_error')") >= 3)
        print("BACnet failure isolated")
        launch(sys.executable, "-m", "simulator.temperature")
        wait_for(lambda: query("SELECT count(*) n FROM readings WHERE point_id LIKE '%.temp_c' "
                               "AND quality='good' AND ts>(SELECT max(ts) FROM readings "
                               "WHERE quality='comm_error')"), 30)
        print("BACnet recovered")
        wait_for(lambda: query("SELECT count(*) n FROM gateway_status "
                               "WHERE (body->>'uptime_s')::int >= 60"), 80)
        print("minute status received")
    finally:
        for p in reversed(processes):
            if p.poll() is None:
                p.terminate()
        for p in processes:
            try:
                p.wait(4)
            except subprocess.TimeoutExpired:
                p.kill()


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        run(folder)

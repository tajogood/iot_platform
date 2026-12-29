import base64
from datetime import datetime,timezone
import os
from pathlib import Path
import time

import pytest

from gateway.handover import convert
from server import ops
from server.ingest import connect
from server.registry import seed

pytestmark=pytest.mark.skipif(os.getenv("STAGE7_TEST")!="1",reason="empty disposable DB required")


@pytest.fixture(scope="module",autouse=True)
def init():
    with connect() as db:
        assert db.execute("SELECT to_regclass('points') t").fetchone()["t"] is None
        db.execute(Path("db/init.sql").read_text())
        seed(db)


def test_certificates():
    assert ops.certificate_due("certs/server.crt",time.time()+91*86400)
    assert ops.certificate_due("absent.crt",time.time())


def test_auth():
    header=lambda s:"Basic "+base64.b64encode(s.encode()).decode()
    assert not ops.login("Basic invalid!",True)
    assert not ops.login(header("bootstrap:wrong"),True)
    assert ops.login(header("bootstrap:"+os.environ["ADMIN_API_KEY"]),True)
    with connect() as db:
        assert db.execute("select count(*) n from device_history where actor='bootstrap'").fetchone()["n"]==2


def test_watchdog(monkeypatch,tmp_path):
    monkeypatch.setattr(ops,"progress",{k:time.monotonic()-120 for k in ("quality","rules","delivery","rollups")})
    monkeypatch.setenv("BACKUP_MARKER",str(tmp_path/"absent"))
    with connect() as db:
        db.execute("""insert into gateway_status(site_id,gateway_id,body)
            values('demo','gw-01','{"sent_at":"2000-01-01T00:00:00Z","low_disk":true}')""")
        assert {"quality","delivery","rules","rollups","clock","space","backup"}<=ops.checks(
            db,datetime.now(timezone.utc),700)
        db.rollback()
    monkeypatch.setattr(ops,"latest",(time.monotonic()-40,[]))
    assert ops.health().status_code==503


def test_database_loss(monkeypatch):
    monkeypatch.setenv("DATABASE_URL","postgresql://localhost:1/absent")
    import asyncio
    async def fail():
        task=asyncio.create_task(ops.watch())
        try:
            for _ in range(50):
                if "storage" in ops.status()["problems"]:
                    return
                await asyncio.sleep(.1)
            pytest.fail("DB failure not detected")
        finally:
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)
    asyncio.run(fail())
    assert ops.health().status_code==503


def test_handover(tmp_path):
    path=Path("docs/contractor-example.csv")
    assert len(convert(path))==3
    assert convert(path,True)[2]["address"]==2
    for src,dst in [("analog-value:2","2"),("SIMULATOR","field"),("제3전시실 온도","제2전시실 온도")]:
        bad=tmp_path/"bad.csv"
        bad.write_text(path.read_text().replace(src,dst))
        with pytest.raises(ValueError):
            convert(bad,True)

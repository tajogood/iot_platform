"""Exclusive, disposable TimescaleDB integration tests."""
import json
import os
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from server.history import aggregate, events, trends
from server.ingest import connect, save
from server.rollups import KST, STEP, cleanup, floor, process, refresh, replace_meter
from transport import ENERGY, GATEWAY, POINT, TEMP

pytestmark = pytest.mark.skipif(os.getenv("STAGE3_TEST") != "1", reason="disposable stage 3 DB only")
T = floor(datetime.now(KST), 86400) - timedelta(days=2)
MINUTE = timedelta(minutes=1)


@pytest.fixture(scope="module", autouse=True)
def init():
    with connect() as db:
        db.execute(Path("db/init.sql").read_text())
        assert db.execute("SELECT count(*) n FROM readings").fetchone()["n"] == 0
        db.execute(Path("db/init.sql").read_text())


def send(rows):
    payload = json.dumps(dict(schema_version=1,gateway_id=GATEWAY,message_id=str(uuid.uuid4()),
        sent_at=T.isoformat(),readings=[dict(ts=t.isoformat(),point_id=p,
        quality="comm_error" if v is None else "good",value=v) for t,p,v in rows])).encode()
    with connect() as db:
        save(db,payload)
        save(db,payload)
    process()


def bins(start,n=1):
    return aggregate(ENERGY,start,start+n*STEP,"15m")["readings"]


def test_kst_and_late_reading():
    send([(T+MINUTE*i,ENERGY,100+i) for i in range(-1,30) if i!=14])
    first,second=bins(T,2)
    assert first["value"] is None and second["value"] is None
    assert first["coverage"] == 14/15
    assert first["ts"].endswith("15:00:00Z")
    assert events(T,T+2*STEP)["events"][0]["reason"]=="gap"
    send([(T+14*MINUTE,ENERGY,114)])
    assert [r["value"] for r in bins(T,2)] == [15,15]
    assert events(T,T+2*STEP)["events"] == []


def test_reset_and_recovery():
    t=T+timedelta(hours=2)
    send([(t+MINUTE*i,ENERGY,200+i if i<4 else i-4) for i in range(-1,30)])
    assert [r["value"] for r in bins(t,2)] == [None,15]
    event=events(t,t+2*STEP)["events"][0]
    assert (event["reason"],event["previous"],event["current_value"])==("reset",203,0)
    with connect() as db:
        row=db.execute("SELECT usage_sum,valid_deltas FROM readings_15m WHERE bucket=%s AND point_id=%s",
                       (t,ENERGY)).fetchone()
        assert row == dict(usage_sum=14,valid_deltas=14)


def test_replacement_even_when_counter_increases():
    t=T+timedelta(hours=3)
    send([(t+i*MINUTE,ENERGY,100+i if i<2 else 9000+i) for i in range(-1,30)])
    with connect() as db:
        replace_meter(db,t+2*MINUTE,"A","B",101,9002)
    process()
    assert [r["value"] for r in bins(t,2)] == [None,15]
    assert events(t,t+STEP)["events"][0]["reason"]=="replacement"


def test_failed_sample_not_zero():
    t=T+timedelta(hours=4)
    send([(t+i*MINUTE,ENERGY,None if i==5 else 300+i) for i in range(-1,15)])
    assert bins(t)[0]["value"] is None
    raw=trends(t,t+STEP,ENERGY)
    assert raw["readings"][5]["value"] is None
    assert raw["missing_ratio"]==pytest.approx(1/15)


def test_weighted_rollup_and_missing():
    t=T+timedelta(hours=7)
    send([(t,POINT,1),(t+STEP,POINT,4),(t+STEP+timedelta(seconds=1),POINT,7)])
    r=aggregate(POINT,t,t+timedelta(hours=1),"1h")["readings"][0]
    assert r["value"]==4 and not r["comparable"]
    assert r["minimum"]==1 and r["maximum"]==7
    day=aggregate(POINT,T,T+timedelta(days=1),"1d")["readings"][0]
    assert day["valid_count"]==3 and day["value"]==4
    assert trends(T,T+timedelta(days=2),TEMP)["missing_ratio"]==1


def test_expiry():
    with connect() as db:
        for age in (0,2,4,7):
            t=datetime(2026-age,1,1,tzinfo=KST)
            db.execute("INSERT INTO readings(site_id,point_id,ts,value,quality,message_id) "
                       "VALUES('demo',%s,%s,12,'good',gen_random_uuid())",(TEMP,t))
            refresh(db,t,t+STEP)
        cleanup(db,datetime(2026,6,1,tzinfo=KST))
        for table,n in [("readings",1),("readings_15m",2),("readings_1h",3),("readings_1d",3)]:
            assert db.execute(f"SELECT count(*) n FROM {table} WHERE point_id=%s",(TEMP,)).fetchone()["n"]==n
        db.rollback()


def test_quality_excluded_from_mean():
    t=T+timedelta(hours=9)
    with connect() as db:
        for i,quality in enumerate(("good","out_of_range","stale")):
            db.execute("INSERT INTO readings(site_id,point_id,ts,value,quality,message_id) "
                       "VALUES('demo',%s,%s,%s,%s,gen_random_uuid())",
                       (TEMP,t+i*MINUTE,20+i*10,quality))
        refresh(db,t,t+STEP)
        r=db.execute("SELECT n,total FROM readings_15m WHERE point_id=%s AND bucket=%s",
                     (TEMP,t)).fetchone()
        assert r==dict(n=1,total=20)
        db.rollback()

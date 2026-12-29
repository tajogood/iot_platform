import json
import os
import uuid
from datetime import datetime,timedelta
from pathlib import Path

import pytest
from psycopg.types.json import Jsonb

from contracts import Sensor,defaults
from server.history import aggregate,trends
from server.ingest import connect,save
from server.registry import record
from server.quality import analyze,correct,Correction,reception
from server.rollups import KST,floor,process
from transport import SITE,GATEWAY,POINT,ENERGY,CONTACT

pytestmark=pytest.mark.skipif(os.getenv("STAGE31_TEST")!="1",reason="isolated DB only")
H=floor(datetime.now(KST),3600)-timedelta(hours=2)
M=timedelta(minutes=1)
P="mediaart.room1.env.temp_c"


@pytest.fixture(scope="module",autouse=True)
def setup():
    with connect() as db:
        db.execute(Path("db/init.sql").read_text())
        assert not db.execute("SELECT 1 FROM points LIMIT 1").fetchone()


def configure(db,spec,ts,state="operating"):
    entry=record(db,spec,state,"tester","test")
    db.execute("UPDATE point_configs SET effective_at=%s WHERE revision=%s",(ts,entry["revision"]))


def put(db,pid,t,value,delay=1):
    db.execute("""INSERT INTO readings(site_id,point_id,ts,message_id,value,quality,received_at)
                  VALUES (%s,%s,%s,gen_random_uuid(),%s,'good',%s)""",
               (SITE,pid,t,value,t+timedelta(seconds=delay)))


def test_reception_exact():
    spec=Sensor(point_id=P,name="온도",source="modbus",address=10,unit="degC",interval_s=60)
    with connect() as db:
        configure(db,spec,H)
        configure(db,spec,H+M*10,"maintenance")
        configure(db,spec,H+M*20)
        for i in range(60):
            if i not in (8,9,59):
                put(db,P,H+i*M,20)
        analyze(db,P,H,H+60*M)
    r=reception(H,H+60*M,point_id=P)[0]
    assert (r["expected"],r["timely"],r["final"],r["excluded_s"])==(50,47,47,600)
    with connect() as db:
        for i in (8,9):
            put(db,P,H+i*M,20,121)
        analyze(db,P,H,H+60*M)
    for level in ("sensor","device","space","gateway","all"):
        for period in ("hour","day","month"):
            r=reception(H,H+60*M,level,period,P)[0]
            assert (r["expected"],r["timely_rate"],r["final_rate"],r["status"])==(50,.94,.98,"주의")
    print("reception",r)


def test_contact_and_intervals():
    t=H-timedelta(hours=3)
    with connect() as db:
        s=next(x for x in defaults() if x.point_id==CONTACT)
        configure(db,s,t)
        for i in range(6):
            put(db,CONTACT,t+timedelta(seconds=10*i),1)
        analyze(db,CONTACT,t,t+2*M)
        s=Sensor(point_id="mediaart.r2.env.rh",name="습도",source="modbus",address=11,unit="%",interval_s=60)
        configure(db,s,t)
        configure(db,s.model_copy(update={"interval_s":120}),t+30*M)
        analyze(db,s.point_id,t,t+60*M)
    c=reception(t,t+60*M,point_id=CONTACT)[0]
    assert (c["expected"],c["final"])==(2,1)
    assert reception(t,t+60*M,point_id=s.point_id)[0]["expected"]==45


def test_all_anomalies():
    t=H-timedelta(hours=1)
    pid="mediaart.total.env.power"
    s=Sensor(point_id=pid,name="총전력",source="modbus",address=13,unit="kW",low=0,high=80,
             max_change=10,stuck_s=120,components=[POINT])
    with connect() as db:
        for builtin in defaults():
            if builtin.point_id in (POINT,ENERGY):
                configure(db,builtin,t)
        configure(db,s,t)
        for week in range(1,5):
            put(db,pid,t-timedelta(weeks=week),10)
        put(db,POINT,t,2)
        for i,v in enumerate([20,20,20,90]):
            put(db,pid,t+i*M,v,-10 if i==3 else 1)
        put(db,ENERGY,t,123)
        put(db,ENERGY,t+M,0)
        for minute in (1,5,4):
            packet=dict(schema_version=1,gateway_id=GATEWAY,message_id=str(uuid.uuid4()),
                        sent_at=t.isoformat(),readings=[dict(point_id=pid,ts=(t+minute*M).isoformat(),
                        value=50,quality="good")])
            save(db,json.dumps(packet).encode())
        for point in (pid,ENERGY):
            analyze(db,point,t,t+8*M)
        kinds={r["kind"] for r in db.execute("SELECT kind FROM data_issues WHERE start_at>=%s AND start_at<%s",
                                              (t,t+8*M)).fetchall()}
        print("detected",sorted(kinds))
        assert {"missing","range","jump","stuck","reverse","duplicate","out_of_order","clock","unusual","sum_mismatch"}<=kinds
        assert db.execute("SELECT value FROM readings WHERE point_id=%s AND ts=%s",(pid,t+M)).fetchone()["value"]==20


def test_correction():
    with connect() as db:
        configure(db,Sensor(point_id="mediaart.lab.env.ppm",name="CO2",source="modbus",
                  address=12,unit="ppm"),H)
        put(db,"mediaart.lab.env.ppm",H,300)
    pid="mediaart.lab.env.ppm"
    correct(Correction(point_id=pid,ts=H,value=410,reason="실측 대조"),"tester")
    process()
    row=trends(H,H+M,pid)["readings"][0]
    assert row["raw_value"]==300 and row["value"]==410 and row["corrected"]
    for unit in ("15m","1h","1d"):
        result=aggregate(pid,H,H+M,unit)["readings"][0]
        assert result["corrected"] and result["value"]==410


def test_gateway_grouping_and_checkpoint():
    from server.quality import interruptions,tick
    result=interruptions(H-timedelta(hours=1),H)
    assert any(item["target"]=="gw-01" and len(item["sensors"])>=2 for item in result)
    with connect() as db:
        db.execute("INSERT INTO quality_checkpoint VALUES (%s,%s)",(SITE,H))
    tick()
    with connect() as db:
        assert db.execute("SELECT count(*) n FROM reception_stats WHERE point_id=%s AND bucket>=%s",
                          (P,H)).fetchone()["n"]>=3

"""Database-backed rule tests with no external mail delivery."""
import os
from datetime import timedelta
from pathlib import Path

import pytest

from server.alerts import dispatch
from server.ingest import connect
from server.rules import cycle,calendar
from simulator.scenarios import CASES,scenario,register,feed,CO2,FIRE,DEMO,HEAT,EXHIBIT,T,S
from transport import SITE,POINT,CONTACT

pytestmark=pytest.mark.skipif(os.getenv("STAGE4_TEST")!="1",reason="fresh disposable stage 4 DB only")


@pytest.fixture(scope="module")
def store():
    with connect() as db:
        assert not db.execute("SELECT to_regclass('readings') t").fetchone()["t"]
        db.execute(Path("db/init.sql").read_text())
        yield db
        db.rollback()


@pytest.fixture
def db(store):
    with store.transaction(force_rollback=True):
        yield store


@pytest.mark.parametrize("name",CASES)
def test_required_scenarios(db,name):
    scenario(db,name)


def test_co2_hysteresis_and_dedup(db):
    register(db,CO2)
    feed(db,CO2,[1001]*10)
    cycle(db,T+540*S,False)
    assert not db.execute("SELECT * FROM alerts").fetchall()
    feed(db,CO2,[1001,1050,990,930],at=T+600*S)
    cycle(db,T+780*S,False)
    rows=db.execute("SELECT * FROM alerts").fetchall()
    assert len(rows)==1 and rows[0]["opened_at"]==T+600*S and not rows[0]["recovered_at"]
    feed(db,CO2,[900],at=T+840*S)
    cycle(db,T+840*S,False)
    assert db.execute("SELECT recovered_at FROM alerts").fetchone()["recovered_at"]==T+840*S


def test_gap_breaks_duration(db):
    register(db,HEAT)
    feed(db,HEAT,[31,31,31,None,31,31,31])
    cycle(db,T+360*S,False)
    assert not db.execute("SELECT * FROM alerts").fetchall()


def test_maintenance_and_testing_suppress(db):
    register(db,HEAT,"maintenance")
    register(db,EXHIBIT,"testing")
    feed(db,HEAT,[35]*8)
    feed(db,EXHIBIT,[0]*8)
    cycle(db,T+480*S)
    assert not db.execute("SELECT * FROM alerts").fetchall()


def test_fire_quality_and_late_recovery(db):
    register(db,FIRE)
    feed(db,FIRE,[1],at=T+3*S,quality="out_of_range")
    cycle(db,T+3*S,False)
    feed(db,FIRE,[0],at=T+S)
    cycle(db,T+4*S,False)
    row=db.execute("SELECT * FROM alerts").fetchone()
    assert row["code"]=="fire" and row["opened_at"]==T+3*S and not row["recovered_at"]
    assert "법정 소방설비의 경보를 따르세요" in row["title"]
    feed(db,FIRE,[0],at=T+5*S)
    cycle(db,T+5*S,False)
    assert db.execute("SELECT recovered_at FROM alerts").fetchone()["recovered_at"]==T+5*S


def test_power_baseline_and_minimum_coverage(db):
    register(db,DEMO[POINT])
    for i,m in enumerate([8,10,10,20],1):
        n=2879 if i==4 else 3600
        db.execute("""INSERT INTO readings_1h(site_id,point_id,bucket,n,slots,total,valid_deltas)
                      VALUES (%s,%s,%s,%s,%s,%s,0)""",(SITE,POINT,T-timedelta(weeks=i),n,n,m*n))
    feed(db,DEMO[POINT],[13])
    cycle(db,T,False)
    assert db.execute("SELECT collecting FROM rule_progress WHERE code='power'").fetchone()["collecting"]
    assert not db.execute("SELECT * FROM alerts").fetchall()
    db.execute("UPDATE readings_1h SET n=2880,slots=2880,total=57600 WHERE slots=2879")
    feed(db,DEMO[POINT],[13],at=T+S)
    cycle(db,T+S,False)
    row=db.execute("SELECT * FROM alerts").fetchone()
    assert row["code"]=="power" and row["detail"]["baseline"]==10


def test_calendar(db):
    monday=T-timedelta(days=1)
    assert not calendar(db,monday) and calendar(db,T)
    db.execute("INSERT INTO calendars VALUES (%s,%s,'event','10:00','11:00','체험')",(SITE,monday.date()))
    assert calendar(db,monday)
    assert not calendar(db,monday+3600*S)


def test_dispatch_retry_and_escalation(db,monkeypatch):
    register(db,DEMO[CONTACT])
    feed(db,DEMO[CONTACT],[1])
    cycle(db,T,False)
    sent=[]
    def fake(job,to):
        sent.append(to)
        if len(sent)==1:
            raise TimeoutError()
    monkeypatch.setenv("ENABLE_DEMO_EMAIL","yes")
    monkeypatch.setenv("ALERT_TO","primary@example.invalid")
    monkeypatch.setenv("ALERT_ESCALATE_TO","backup@example.invalid")
    dispatch(db,T,fake)
    assert not dispatch(db,T+29*S,fake)
    dispatch(db,T+30*S,fake)
    assert not dispatch(db,T+899*S,fake)
    dispatch(db,T+900*S,fake)
    assert sent==["primary@example.invalid"]*2+["backup@example.invalid"]
    assert [r["attempts"] for r in db.execute("SELECT attempts FROM notification_jobs ORDER BY tier")]==[2,1]


def test_all_silent_produces_one_incident_even_before_heartbeat_expires(db):
    register(db,DEMO[POINT])
    register(db,DEMO[CONTACT])
    feed(db,DEMO[POINT],[2])
    feed(db,DEMO[CONTACT],[0])
    db.execute("INSERT INTO gateway_status VALUES (%s,'gw-01','{}',%s)",(SITE,T))
    for t in (T+4*S,T+40*S,T+130*S):
        cycle(db,t)
    assert [a["code"] for a in db.execute("SELECT code FROM alerts")]==["gateway"]


def test_fire_future_clock_not_suppressed(db):
    register(db,FIRE)
    feed(db,FIRE,[1],at=T+300*S)
    cycle(db,T,False)
    assert db.execute("SELECT code FROM alerts").fetchone()["code"]=="fire"


def test_unconfigured_email_does_not_send(db,monkeypatch):
    register(db,FIRE)
    feed(db,FIRE,[1])
    cycle(db,T,False)
    monkeypatch.delenv("ENABLE_DEMO_EMAIL",raising=False)
    def forbidden(*args):
        pytest.fail("external mail attempted")
    dispatch(db,T,forbidden)
    assert db.execute("SELECT status FROM notification_jobs WHERE tier=1").fetchone()["status"]=="disabled"

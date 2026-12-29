"""Isolated, accelerated stage 4 checks. Each case rolls back its own data."""
import argparse
from datetime import datetime,timedelta
import json
from pathlib import Path
import uuid

from server.ingest import connect, save
from server.registry import record
from server.rules import cycle
from server.quality import analyze
from server.rollups import KST,refresh,replace_meter
from contracts import Sensor,defaults
from transport import SITE,GATEWAY,POINT,TEMP,ENERGY,CONTACT

T=datetime(2026,12,29,10,tzinfo=KST)
S=timedelta(seconds=1)
DEMO={s.point_id:s for s in defaults()}
EXHIBIT=Sensor(point_id="mediaart.hall.projector.power_kw",name="프로젝터",
               source="modbus",address=13,unit="kW")
HEAT=Sensor(point_id="mediaart.server_room.env.temp_c",name="장비실 온도",
            source="modbus",address=10,unit="degC")
CO2=Sensor(point_id="mediaart.hall.env.co2",name="전시실 이산화탄소",
           source="modbus",address=12,unit="ppm")
FIRE=Sensor(point_id="mediaart.hall.safety.fire",name="화재수신기",
            source="contact",address=1,unit="bool",interval_s=1)


def register(db,spec,state="operating"):
    rev=record(db,spec,state,"test","모의 장치",True)["revision"]
    db.execute("UPDATE point_configs SET effective_at=%s WHERE revision=%s",(T-10*S,rev))


def feed(db,spec,values,step=None,at=T,quality="good"):
    rows=[dict(point_id=spec.point_id,ts=(at+i*(step or spec.interval_s)*S).isoformat(),
               value=v,quality=quality) for i,v in enumerate(values) if v is not None]
    # Simulated measurement and arrival clock. Use the same inbox writer as MQTT.
    for i in range(0,len(rows),1000):
        msg=dict(schema_version=1,gateway_id=GATEWAY,message_id=str(uuid.uuid4()),
                 sent_at=at.isoformat(),readings=rows[i:i+1000])
        save(db,json.dumps(msg).encode())
        db.execute("UPDATE readings SET received_at=ts+interval '1 second' WHERE message_id=%s",
                   (msg["message_id"],))


CASES={
    "closed_hvac":("휴관일 냉방","hvac"),
    "projector_off":("전시 장비 꺼짐","exhibit"),
    "heat":("장비실 과열","heat"),
    "leak":("누수","leak"),
    "silent":("센서 멈춤","silent"),
    "missing":("값 누락","missing"),
    "range":("범위 밖","range"),
    "jump":("급변","jump"),
    "stuck":("고정된 값","stuck"),
    "reset":("계량기 초기화","reset"),
    "clock":("시각 오류","clock"),
    "replacement":("센서 교체","replacement"),
    "gateway":("게이트웨이 정지","gateway"),
    "internet":("인터넷 끊김","gateway"),
}


def scenario(db,case):
    expected=CASES[case][1]
    end=T
    quality=None
    if case=="closed_hvac":
        db.execute("INSERT INTO calendars VALUES (%s,%s,'closed','09:00','18:00','휴관')",(SITE,T.date()))
        register(db,DEMO[POINT])
        feed(db,DEMO[POINT],[2]*1802)
        end=T+1801*S
    elif case in ("heat","projector_off","leak"):
        spec,value,count={"heat":(HEAT,32,7),"projector_off":(EXHIBIT,0,5),
                          "leak":(DEMO[CONTACT],1,3)}[case]
        register(db,spec)
        feed(db,spec,[value]*count)
        end=T+spec.interval_s*count*S
    elif case in ("silent","gateway","internet"):
        register(db,DEMO[TEMP])
        feed(db,DEMO[TEMP],[22])
        if case!="silent":
            register(db,DEMO[CONTACT])
            feed(db,DEMO[CONTACT],[0])
        end=T+(7 if case=="silent" else 130)*S
        db.execute("INSERT INTO gateway_status VALUES (%s,%s,'{}',%s)",(SITE,GATEWAY,T))
        if case=="internet":
            # Simulate measurements that continue locally but do not reach the server.
            from gateway.outbox import Outbox
            box=Outbox(":memory:")
            for i in range(1,66):
                box.add([dict(point_id=TEMP,ts=(T+i*2*S).isoformat(),value=22,quality="good")])
            assert box.count()==65
            box.db.close()
    elif case in ("reset","replacement"):
        register(db,DEMO[ENERGY])
        feed(db,DEMO[ENERGY],[100,101,2 if case=="reset" else 9000])
        if case=="replacement":
            replace_meter(db,T+120*S,"previous","next",101,9000)
        refresh(db,T,T+900*S)
        end=T+120*S
        quality=db.execute("SELECT reason FROM meter_events WHERE ts=%s",(end,)).fetchone()["reason"]
    else:
        spec=CO2.model_copy(update={"high":2500,"max_change":500,"stuck_s":120})
        register(db,spec)
        values={"missing":[500,None,501],"range":[2800],"jump":[400,950],
                "stuck":[510,510,510],"clock":[500]}[case]
        feed(db,spec,values)
        if case=="clock":
            db.execute("UPDATE readings SET received_at=ts-interval '10 seconds'")
        end=T+len(values)*60*S
        analyze(db,spec.point_id,T,end)
        flags=db.execute("SELECT kind FROM data_issues WHERE point_id=%s",(spec.point_id,)).fetchall()
        assert [f["kind"] for f in flags]==[expected],flags
        quality=expected
    while cycle(db,end,watch=case in ("silent","gateway","internet"))==1024:
        pass
    rows=db.execute("SELECT code FROM alerts").fetchall()
    if quality:
        assert not rows and quality==expected,(case,quality,rows)
    else:
        assert [r["code"] for r in rows]==[expected],(case,rows)
    print(CASES[case][0],"→","품질 표시" if quality else "알림 1건",expected)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("case",choices=["all",*CASES],nargs="?",default="all")
    choice=parser.parse_args().case
    if not __debug__:
        raise RuntimeError("시험 검증을 활성화하세요")
    with connect() as db:
        if db.execute("SELECT to_regclass('readings') t").fetchone()["t"]:
            raise RuntimeError("비어 있는 전용 시험 DB가 필요합니다")
        db.execute(Path("db/init.sql").read_text())
        for name in CASES if choice=="all" else [choice]:
            with db.transaction(force_rollback=True):
                scenario(db,name)
        db.rollback()


if __name__=="__main__":
    main()

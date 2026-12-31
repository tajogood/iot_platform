"""Evaluate committed original signals. No equipment control path."""
from server import ops
from server.alarm_policy import evaluate_policies
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from statistics import median

from psycopg.types.json import Jsonb

from server.ingest import connect
from server.rollups import floor, KST
from transport import SITE, GATEWAY, CONTACT

CUSTOM = {"upper":"센서 상한 초과","lower":"센서 하한 미달"}
TITLES = {
    "compound": "복합 조건 충족",
    **CUSTOM,
    "hvac": "운영 시간 외에 냉난방이 켜져 있습니다",
    "power": "같은 요일과 시간대보다 전력을 많이 사용합니다",
    "co2": "이산화탄소 농도가 높습니다. 환기 상태를 확인하세요",
    "heat": "장비실 온도가 높습니다",
    "exhibit": "전시 장비 전력이 낮습니다. 작동 상태를 확인하세요",
    "leak": "누수 신호가 감지됐습니다",
    "fire": "화재수신기 화재 신호 · 법정 소방설비의 경보를 따르세요",
    "fire_fault": "화재수신기 고장 신호 · 법정 소방설비의 경보를 따르세요",
    "silent": "센서에서 새 값이 오지 않습니다",
    "gateway": "게이트웨이 또는 수집 경로를 확인하세요",
}
TITLES.update({"ops_"+k:v for k,v in ops.LABELS.items()})
SAFETY = {"fire","fire_fault","leak"}


def calendar(db, now):
    local = now.astimezone(KST)
    row = db.execute("SELECT * FROM calendars WHERE site_id=%s AND day=%s",
                     (SITE,local.date())).fetchone()
    if row:
        return row["kind"]!="closed" and row["opens"]<=local.time()<row["closes"]
    return local.weekday()!=0 and 9<=local.hour<18


def record_action(db, aid, action, note, now, actor="system"):
    db.execute("INSERT INTO alert_actions(alert_id,actor,action,note,at) VALUES (%s,%s,%s,%s,%s)",
               (aid,actor,action,note,now))


def signal(db, code, target, active, now, detail):
    if active:
        row=db.execute("""INSERT INTO alerts(site_id,code,target,title,opened_at,detail)
            VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id""",
            (SITE,code,target,(detail["name"] if code=="compound" else TITLES[code]),now,Jsonb(detail))).fetchone()
        if row:
            aid=row["id"]
            record_action(db,aid,"open",(detail["name"] if code=="compound" else TITLES[code]),now)
            if code!="compound":
                db.execute("""INSERT INTO notification_jobs(alert_id,tier,due)
                VALUES (%s,1,%s),(%s,2,%s)""",(aid,now,aid,now+timedelta(minutes=15)))
    else:
        row=db.execute("""UPDATE alerts SET recovered_at=%s WHERE site_id=%s AND code=%s
            AND target=%s AND recovered_at IS NULL AND opened_at<=%s RETURNING id""",
            (now,SITE,code,target,now)).fetchone()
        if row:
            record_action(db,row["id"],"recovered",detail.get("reason","정상 복귀"),now)


def codes(spec):
    pid=spec["point_id"]
    building,space,device,metric=pid.split(".")
    if spec["source"]=="contact":
        if metric=="door":
            return []
        return ["leak" if pid==CONTACT else metric]
    if spec["unit"]=="ppm":
        return ["co2"]
    if spec["unit"]=="degC" and space in ("server_room","equipment_room"):
        return ["heat"]
    if spec["unit"]=="kW":
        extra={"hvac":["hvac"],"exhibit":["exhibit"],"projector":["exhibit"]}.get(device,[])
        return extra+["power"]
    return []


def baseline(db,pid,ts,period):
    # Compare only complete historical hours with >=80% coverage.
    rows=db.execute("""SELECT total/n AS mean FROM readings_1h
        WHERE site_id=%s AND point_id=%s AND bucket=ANY(%s) AND n>0
          AND slots*%s>=2880""",
        (SITE,pid,[floor(ts,3600)-timedelta(weeks=i) for i in range(1,5)],period)).fetchall()
    if len(rows)==4:
        return median(r["mean"] for r in rows)


def evaluate(db,event,spec,rules,now,thresholds=None):
    pid,ts,v=event["point_id"],event["ts"],event["value"]
    period=spec["interval_s"]
    extra={}
    if thresholds and ts>=thresholds["updated_at"]:
        extra={k:v for k,v in thresholds["config"].items() if k in CUSTOM and v}
    for code in codes(spec)+list(extra):
        if ts>now+timedelta(seconds=5):
            if code not in SAFETY or not v:
                continue
            # Preserve an asserted contact even when its clock is unreliable.
            ts=now
        rule=extra[code] if code in extra else rules[code]
        prev=db.execute("SELECT * FROM rule_progress WHERE site_id=%s AND code=%s AND target=%s",
                        (SITE,code,pid)).fetchone()
        if prev and prev["last_ts"]>=ts:
            continue
        since=prev["since_ts"] if prev else None
        if prev and (ts-prev["last_ts"]).total_seconds()>period*1.5:
            since=None
        insufficient=False
        evidence=dict(value=v,unit=spec["unit"],quality=event["quality"],name=spec["name"],
                      threshold=rule["trip"],required_s=rule["hold_s"])
        if code in CUSTOM:
            evidence["release"]=rule["release"]
        if v is None or (code not in SAFETY and event["quality"]!="good"):
            since=None
        else:
            applicable=True
            trip,release=rule["trip"],rule["release"]
            if code=="power":
                base=baseline(db,pid,ts,period)
                insufficient=base is None
                applicable=base is not None and base>0
                if applicable:
                    evidence["baseline"]=base
                    trip,release=base*trip,base*release
            elif code in ("hvac","exhibit"):
                applicable=calendar(db,ts)==(code=="exhibit")
            if code in ("exhibit","lower"):
                over,clear=v<trip,v>=release
            elif code in SAFETY or code=="power":
                over,clear=v>=trip,v<=release
            else:
                over,clear=v>trip,v<=release
            if not applicable:
                since=None
                if not insufficient:
                    signal(db,code,pid,False,ts,{"reason":"운영 조건 종료"})
            elif over:
                since=since or ts
                if (ts-since).total_seconds()>=rule["hold_s"]:
                    evidence["since"]=since.isoformat()
                    signal(db,code,pid,True,ts,evidence)
            else:
                since=None
                if clear and event["quality"]=="good":
                    signal(db,code,pid,False,ts,{})
        db.execute("""INSERT INTO rule_progress VALUES (%s,%s,%s,%s,%s,%s)
            ON CONFLICT(site_id,code,target) DO UPDATE SET last_ts=excluded.last_ts,
              since_ts=excluded.since_ts,collecting=excluded.collecting""",
            (SITE,code,pid,ts,since,insufficient))


def watchdog(db,now,rules,points):
    latest=db.execute("SELECT max(received_at) t FROM gateway_status WHERE site_id=%s AND gateway_id=%s",
                      (SITE,GATEWAY)).fetchone()["t"]
    operating=[p for p in points if p["state"]=="operating"]
    if not operating:
        return
    age=(now-(latest or min(p["effective_at"] for p in operating))).total_seconds()
    # Query once per sweep, even for many points. Communication errors are proof of a
    # live transport but are not fresh, valid measurements.
    rows=db.execute("""SELECT p.point_id,r.ts,r.quality FROM points p LEFT JOIN LATERAL
        (SELECT ts,quality FROM readings WHERE site_id=p.site_id AND point_id=p.point_id
         AND ts<=%s ORDER BY ts DESC LIMIT 1) r ON true WHERE p.site_id=%s AND p.state='operating'""",
        (now,SITE)).fetchall()
    samples={r["point_id"]:r for r in rows}
    checks=[]
    for p in operating:
        pid=p["point_id"]
        period=10 if p["source"]=="contact" else p["spec"]["interval_s"]
        row=samples.get(pid)
        valid=row and row["quality"] in ("good","out_of_range")
        last=row["ts"] if valid else None
        if row and row["ts"] and not valid:
            previous=db.execute("""SELECT ts FROM readings WHERE site_id=%s AND point_id=%s
                AND ts<=%s AND quality IN ('good','out_of_range') ORDER BY ts DESC LIMIT 1""",
                (SITE,pid,now)).fetchone()
            last=previous["ts"] if previous else None
        silence=(now-max(p["effective_at"],last or p["effective_at"])).total_seconds()
        checks.append((p,period,silence,bool(last)))
    # When every input has gone quiet together, avoid a storm of individual alerts
    # while waiting for the next minute heartbeat.
    local=[c for c in checks if c[0]["source"]!="push"]
    local_ids={c[0]["point_id"] for c in local}
    newest=max([c[0]["effective_at"] for c in local]+
               [r["ts"] for r in rows if r["point_id"] in local_ids and r["ts"]],default=now)
    quiet=(now-newest).total_seconds()
    common=len(local)>1 and quiet>=min(c[1] for c in local)*rules["silent"]["trip"] and age>=quiet
    offline=age>=rules["gateway"]["trip"] or common
    if local and (offline or age<=rules["gateway"]["release"]):
        signal(db,"gateway",GATEWAY,offline,now,{"silence_s":age,"all_inputs_quiet":common})
    for p,period,silence,valid in checks:
        pid=p["point_id"]
        if offline and p["source"]!="push":
            signal(db,"silent",pid,False,now,{"reason":"게이트웨이 단절로 통합"})
        elif silence>=period*rules["silent"]["trip"]:
            signal(db,"silent",pid,True,now,{"silence_s":silence,"name":p["name"]})
        elif valid and silence<=period*rules["silent"]["release"]:
            signal(db,"silent",pid,False,now,{})


def cycle(db,now,watch=True):
    if not db.execute("SELECT pg_try_advisory_xact_lock(417001) ok").fetchone()["ok"]:
        return 0
    from server.registry import resume_due
    resume_due(db,now)
    rules={r["code"]:r for r in db.execute("SELECT * FROM rules WHERE site_id=%s",(SITE,))}
    points={p["point_id"]:p for p in db.execute("""SELECT p.*,c.effective_at FROM points p
        JOIN point_configs c USING(revision) WHERE p.site_id=%s""",(SITE,))}
    limits={r["point_id"]:r for r in db.execute(
        "SELECT point_id,config,updated_at FROM sensor_thresholds WHERE site_id=%s",(SITE,))}
    jobs=db.execute("""WITH batch AS (
        DELETE FROM rule_inbox WHERE seq IN (SELECT seq FROM rule_inbox WHERE site_id=%s
          ORDER BY seq LIMIT 1024) RETURNING *)
        SELECT * FROM batch ORDER BY ts,seq""",(SITE,)).fetchall()
    for event in jobs:
        p=points.get(event["point_id"])
        if p and p["state"]=="operating" and event["ts"]>=p["effective_at"]:
            evaluate(db,event,p["spec"],rules,now,limits.get(p["point_id"]))
    if watch:
        watchdog(db,now,rules,points.values())
        evaluate_policies(db,now,points,signal)
    return len(jobs)


def run_cycle(watch):
    with connect() as db:
        return cycle(db,datetime.now(timezone.utc),watch)


async def worker():
    i=0
    while True:
        try:
            n=await asyncio.to_thread(run_cycle,i%4==0)
            i+=1
            ops.beat("rules")
        except Exception:
            logging.exception("규칙 평가 재시도")
            n=0
        await asyncio.sleep(.05 if n==1024 else .5)

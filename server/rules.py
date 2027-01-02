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
    "agent_ha": "이중화 인계 대상의 설정과 상태 보고를 확인하세요",
    "agent_offline": "HTTP 게이트웨이 상태 보고가 중단됐습니다",
    "agent_restart": "게이트웨이 프로그램이 반복해서 재시작됐습니다",
    "agent_modbus": "Modbus 통신이 반복 실패해 재시도를 제한합니다",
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
            if "resolution" in detail:
                db.execute("UPDATE alerts SET detail=detail || %s WHERE id=%s",
                           (Jsonb({"resolution":detail["resolution"]}),row["id"]))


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


def resolution(code,previous,boot,counters,reason):
    if reason:
        return dict(kind="excluded",reason=reason)
    baseline=previous.get("baseline",{})
    same=bool(boot and boot==baseline.get("boot"))
    if same and code=="agent_offline":
        before=baseline.get("reconnections")
        retries=counters.get("retry_count") or 0
        if retries or (before is not None and counters.get("reconnections",0)>before):
            return dict(kind="automatic",reason="동일 실행 세션에서 상태 보고 재시도 성공")
    if same and code=="agent_modbus":
        before,after=baseline.get("verified"),counters.get("verified")
        unchanged=baseline.get("discarded") is not None and baseline["discarded"]==counters.get("discarded")
        if unchanged and before is not None and after is not None and after-before>=previous.get("isolated",1):
            return dict(kind="automatic",reason="장기 대기 해제 및 Modbus 재시도 측정값 확인")
    reasons={"agent_modbus":"장기 대기 해제 · 자동 복구 근거 부족",
             "agent_restart":"반복 재시작 경보 조건 해제",
             "agent_offline":"상태 보고 재개 · 자동 복구 근거 부족"}
    return dict(kind="cleared",reason=reasons[code])


def agent_watchdog(db,now):
    from server.ha import snapshot
    pairs,_=snapshot(db,watch=True)
    incidents={row["target"] for row in db.execute("""SELECT target FROM alerts
        WHERE site_id=%s AND code='agent_ha' AND recovered_at IS NULL""",(SITE,))}
    for p in pairs:
        check=p["check"]
        if check["issues"]:
            target=check["target"]
            if target not in incidents:
                signal(db,"agent_ha",target,True,now,dict(name=check["issues"][0],**check))
            incidents.discard(target)
    for target in incidents:
        signal(db,"agent_ha",target,False,now,{"reason":"인계 조건 복구 또는 대상 변경"})
    # One incident per gateway and cause, even when hundreds of sensors share a bus.
    active={(r["target"],r["code"]):r["detail"] for r in db.execute(
        """SELECT target,code,detail FROM alerts WHERE site_id=%s AND recovered_at IS NULL
           AND code IN ('agent_offline','agent_restart','agent_modbus')""",(SITE,))}
    rows=db.execute("""SELECT g.gateway_id,g.name,g.enabled,g.timeout_s,q.received_at,
        q.body->'remote'->>'boot' AS boot,q.body->'remote'->>'period' AS period,q.body->'remote'->>'uptime' AS uptime,
        q.body->'remote'->'recovery' AS recovery FROM push_gateways g
        LEFT JOIN push_queue_status q USING(site_id,gateway_id) WHERE g.site_id=%s""",(SITE,))
    offline=set()
    for row in rows:
        gid=row["gateway_id"]
        def report(code,problem,**detail):
            previous=active.get((gid,code))
            if problem==(previous is not None):
                return
            counters=row["recovery"] or {}
            if problem:
                detail["baseline"]={k:counters.get(k) for k in ("reconnections","verified","discarded")}
                detail["baseline"]["boot"]=row["boot"]
            else:
                result=resolution(code,previous,row["boot"],counters,detail.get("reason"))
                detail.update(resolution=result,reason=result["reason"])
            signal(db,code,gid,problem,now,dict(name=row["name"],**detail))
        if not row["enabled"] or not row["period"]:
            for code in ("agent_offline","agent_restart","agent_modbus"):
                report(code,False,reason="수신 중지 또는 에이전트 보고 대상 해제")
            continue
        age=(now-row["received_at"]).total_seconds()
        timeout=max(row["timeout_s"],2*int(row["period"])+5)
        report("agent_offline",age>=timeout,silence_s=int(age),timeout_s=timeout)
        if age>=timeout:
            offline.add(gid)
            continue  # Old reports cannot prove a recovery.
        recovery=row["recovery"]
        if recovery:
            report("agent_modbus",recovery["isolated"]>0,isolated=recovery["isolated"])
            report("agent_restart",recovery["restarts"]>=3 and int(row["uptime"])<600,
                   restarts=recovery["restarts"],last_exit=recovery["last_exit"])
        else:
            for code in ("agent_modbus","agent_restart"):
                report(code,False,reason="자동 복구 상태 보고 대상 해제")
    if offline:
        for pair in db.execute("""SELECT main_id FROM gateway_pairs WHERE site_id=%s
                AND holder=spare_id AND expires>clock_timestamp()""",(SITE,)):
            offline.discard(pair["main_id"])
    return offline


def watchdog(db,now,rules,points):
    unavailable=agent_watchdog(db,now)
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
        if p["source"]=="push" and p["spec"].get("gateway_id") in unavailable:
            # Keep existing sensor incidents open until an actual reading arrives.
            continue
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

"""Quality reports are computed from immutable originals, never substituted values."""
from server import ops
import asyncio
import logging
import math
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Literal

from fastapi import Depends, HTTPException
from psycopg.types.json import Jsonb
from pydantic import AwareDatetime, Field, model_validator

from contracts import Sensor, Strict
from server.ingest import connect
from server.registry import admin, get, log, manage, views
from server.rollups import KST, enqueue, floor
from transport import ENERGY, GATEWAY, SITE

HOUR=timedelta(hours=1)
UTC=timezone.utc


def versions(db,pid,start,end):
    return db.execute("""
        SELECT effective_at, state, spec FROM point_configs
        WHERE site_id=%s AND point_id=%s AND effective_at<%s AND
          (effective_at>=%s OR revision=(SELECT revision FROM point_configs
           WHERE site_id=%s AND point_id=%s AND effective_at<%s
           ORDER BY effective_at DESC,revision DESC LIMIT 1))
        ORDER BY effective_at,revision""",(SITE,pid,end,start,SITE,pid,start)).fetchall()


def segments(configs,start,end):
    for i,c in enumerate(configs):
        lo=max(start,c["effective_at"])
        hi=min(end,configs[i+1]["effective_at"]) if i+1<len(configs) else end
        if hi>lo:
            yield lo,hi,c["state"],Sensor.model_validate(c["spec"])


def count_slots(lo,hi,period):
    # Count scheduled UTC ticks in the half-open active interval.
    return math.ceil(hi.timestamp()/period)-math.ceil(lo.timestamp()/period)


def analyze(db,pid,start,end):
    configs=versions(db,pid,start,end)
    issues=[]
    expected=timely=final=excluded=0
    for lo,hi,state,spec in segments(configs,start,end):
        if state=="maintenance":
            excluded+=(hi-lo).total_seconds()
        if state!="operating":
            continue
        period=spec.period
        step=timedelta(seconds=period)
        first=math.ceil(lo.timestamp()/period)
        stop=math.ceil(hi.timestamp()/period)
        expected+=stop-first
        rows=db.execute("""SELECT ts,value,quality,received_at FROM readings
            WHERE site_id=%s AND point_id=%s AND ts>=%s AND ts<%s ORDER BY ts""",
            (SITE,pid,lo,hi)).fetchall()
        prev=db.execute("""SELECT ts,value,quality FROM readings WHERE site_id=%s
            AND point_id=%s AND ts<%s ORDER BY ts DESC LIMIT 1""",(SITE,pid,lo)).fetchone()
        history=defaultdict(list)
        # Only the same weekday and hour of the previous four weeks.
        hist=db.execute("""SELECT ts,value FROM generate_series(1,4) AS weeks(w)
            CROSS JOIN LATERAL (SELECT ts,value FROM readings
             WHERE site_id=%s AND point_id=%s AND quality='good'
               AND ts>=%s::timestamptz-w*interval '7 days'
               AND ts<%s::timestamptz-w*interval '7 days') samples""",
            (SITE,pid,start,start+HOUR)).fetchall()
        for h in hist:
            history[h["ts"].astimezone(KST).date()].append(h["value"])
        base=median([median(v) for v in history.values()]) if len(history)>=4 else None
        parts=defaultdict(dict)
        if spec.components:
            for part in db.execute("""SELECT ts,point_id,value FROM readings WHERE site_id=%s
                    AND point_id=ANY(%s) AND ts>=%s AND ts<%s AND quality='good'""",
                    (SITE,spec.components,lo,hi)):
                parts[int(part["ts"].timestamp()//period)][part["point_id"]]=part["value"]
        seen=set()
        good=set()
        ontime=set()
        same_since=None
        if spec.stuck_s and prev and prev["quality"]=="good":
            prior=db.execute("""SELECT ts,value,quality FROM readings WHERE site_id=%s
               AND point_id=%s AND ts<%s AND ts>=%s ORDER BY ts DESC""",
               (SITE,pid,lo,lo-timedelta(seconds=spec.stuck_s)-step)).fetchall()
            for sample in prior:
                if sample["value"]!=prev["value"] or sample["quality"]!="good":
                    break
                same_since=sample["ts"]
        for r in rows:
            t,v=r["ts"],r["value"]
            slot=int(t.timestamp()//period)
            def add(kind,**detail):
                issues.append((kind,t,t,detail))
            if t>r["received_at"]+timedelta(seconds=5):
                add("clock")
            out=r["quality"]=="out_of_range" or (v is not None and
                ((spec.low is not None and v<spec.low) or (spec.high is not None and v>spec.high)))
            if out:
                add("range",value=v)
            if first<=slot<stop:
                seen.add(slot)
                if r["quality"]=="good" and not out:
                    good.add(slot)
                    if r["received_at"]<=t+step*2:
                        ontime.add(slot)
            if v is None:
                add("comm_error")
                same_since=None
                prev=None
                continue
            if prev and prev["value"] is not None:
                diff=v-prev["value"]
                if spec.max_change is not None and abs(diff)>spec.max_change and t-prev["ts"]<=step*1.5:
                    add("jump",change=diff)
                if pid==ENERGY and diff<0:
                    add("reverse",change=diff)
                if diff!=0 or t-prev["ts"]>step*1.5:
                    same_since=t
            if same_since is None:
                same_since=t
            if spec.stuck_s and (t-same_since).total_seconds()>=spec.stuck_s:
                if issues and issues[-1][0]=="stuck":
                    issues[-1]=("stuck",issues[-1][1],t,{})
                else:
                    issues.append(("stuck",max(lo,same_since),t,{}))
            if base is not None and abs(v-base)>max(abs(base)*spec.deviation,1e-9):
                add("unusual",baseline=base)
            if spec.components and len(parts[slot])==len(spec.components):
                total=sum(parts[slot].values())
                if abs(v-total)>max(abs(v)*spec.tolerance,1e-9):
                    add("sum_mismatch",total=total)
            prev=r
        timely+=len(ontime)
        final+=len(good)
        cursor=first
        for slot in sorted(seen)+[stop]:
            if slot>cursor:
                issues.append(("missing",datetime.fromtimestamp(cursor*period,UTC),
                               min(hi,datetime.fromtimestamp(slot*period,UTC)),{"slots":slot-cursor}))
            cursor=slot+1
    db.execute("""DELETE FROM data_issues WHERE site_id=%s AND point_id=%s AND start_at>=%s AND start_at<%s
                  AND kind NOT IN ('duplicate','out_of_order')""",(SITE,pid,start,start+HOUR))
    if issues:
        with db.cursor() as cur:
            cur.executemany("""INSERT INTO data_issues VALUES (%s,%s,%s,%s,%s,%s)
                ON CONFLICT(site_id,point_id,kind,start_at) DO UPDATE
                SET end_at=excluded.end_at,detail=excluded.detail""",
                [(SITE,pid,k,a,b,Jsonb(d)) for k,a,b,d in issues])
    db.execute("""INSERT INTO reception_stats VALUES (%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT(site_id,point_id,bucket) DO UPDATE SET expected=excluded.expected,
        timely=excluded.timely,final_count=excluded.final_count,excluded_s=excluded.excluded_s""",
        (SITE,pid,start,expected,timely,final,excluded))


def drain(now):
    with connect() as db:
        jobs=db.execute("""DELETE FROM quality_jobs WHERE (site_id,point_id,bucket) IN (
          SELECT site_id,point_id,bucket FROM quality_jobs WHERE site_id=%s AND bucket<=%s
          ORDER BY bucket LIMIT 128 FOR UPDATE SKIP LOCKED) RETURNING point_id,bucket""",(SITE,now)).fetchall()
        ids={(j["point_id"],j["bucket"]) for j in jobs}
        # Re-evaluate totals when any of their components arrives late.
        specs=db.execute("SELECT point_id,spec FROM points WHERE site_id=%s",(SITE,)).fetchall()
        for row in specs:
            components=row["spec"].get("components",[])
            for j in jobs:
                if j["point_id"] in components:
                    ids.add((row["point_id"],j["bucket"]))
        for pid,bucket in sorted(ids):
            analyze(db,pid,bucket,min(now,bucket+HOUR))
        return len(jobs)


def tick():
    now=datetime.now(UTC)
    current=floor(now,3600)
    with connect() as db:
        last=db.execute("SELECT bucket FROM quality_checkpoint WHERE site_id=%s FOR UPDATE",
                        (SITE,)).fetchone()
        first=max(last["bucket"],current-timedelta(days=365)) if last else current
        db.execute("""INSERT INTO quality_jobs
            SELECT DISTINCT c.site_id,c.point_id,b
            FROM point_configs c CROSS JOIN generate_series(%s::timestamptz,%s::timestamptz,interval '1 hour') b
            WHERE c.site_id=%s AND c.effective_at<b+interval '1 hour'
              AND c.state IN ('operating','maintenance')
              AND NOT EXISTS (SELECT 1 FROM point_configs n WHERE n.site_id=c.site_id
                 AND n.point_id=c.point_id AND n.revision>c.revision AND n.effective_at<=b)
            ON CONFLICT DO NOTHING""",(first,current,SITE))
        db.execute("""INSERT INTO quality_checkpoint VALUES (%s,%s)
            ON CONFLICT(site_id) DO UPDATE SET bucket=excluded.bucket""",(SITE,current))
        db.execute("DELETE FROM config_feedback WHERE request_id!='config' AND received_at<now()-interval '1 day'")
    return drain(now)


async def monitor():
    while True:
        try:
            more=await asyncio.to_thread(tick)
            ops.beat("quality")
            while more==128:
                more=await asyncio.to_thread(drain,datetime.now(UTC))
        except Exception:
            logging.exception("품질 계산 실패")
        await asyncio.sleep(15)


@views.get("/reception")
def reception(start:AwareDatetime,end:AwareDatetime,
              group:Literal["sensor","device","space","gateway","all"]="sensor",
              interval:Literal["hour","day","month"]="hour",point_id:str|None=None):
    if end<=start or start!=floor(start,3600) or end!=floor(end,3600):
        raise HTTPException(422,"시작·종료 시각을 정시로 지정하세요")
    key={"sensor":"r.point_id","space":"split_part(r.point_id,'.',2)",
         "device":"CASE WHEN p.spec->>'gateway_id' IN ('_direct','_mqtt') THEN 'push:'||p.point_id WHEN p.source='push' THEN 'push:'||(p.spec->>'gateway_id') WHEN p.source='bacnet' THEN 'bacnet-601' ELSE 'modbus-1' END",
         "gateway":"CASE WHEN p.spec->>'gateway_id'='_direct' THEN '센서 직접 수신' WHEN p.spec->>'gateway_id'='_mqtt' THEN '외부 MQTT' ELSE coalesce(p.spec->>'gateway_id','gw-01') END","all":"'demo'::text"}[group]
    with connect() as db:
        limits=db.execute("SELECT * FROM quality_limits WHERE site_id=%s",(SITE,)).fetchone()
        rows=db.execute(f"""SELECT {key} AS name,
            date_trunc('{interval}',bucket,'Asia/Seoul') AS bucket,
            sum(expected)::bigint expected,sum(timely)::bigint timely,sum(final_count)::bigint final,
            sum(excluded_s) excluded_s FROM reception_stats r JOIN points p USING(site_id,point_id)
            WHERE site_id=%s AND bucket>=%s AND bucket<%s AND (%s::text IS NULL OR r.point_id=%s)
            GROUP BY 1,2 ORDER BY sum(final_count)::float/nullif(sum(expected),0),2,1""",
            (SITE,start,end,point_id,point_id)).fetchall()
    for row in rows:
        n=row["expected"]
        row["timely_rate"]=row["timely"]/n if n else None
        value=row["final_rate"]=row["final"]/n if n else None
        row["status"]="산정 제외" if not n else "정상" if value>=limits["normal"] else (
            "주의" if value>=limits["warning"] else "점검 필요")
        row["likely_cause"]=None if not n else ("인터넷 또는 전송 지연" if row["timely"]<row["final"]
            else "센서 또는 장치 통신 확인" if row["final"]<n else None)
    return rows


@views.get("/issues")
def issues(start:AwareDatetime,end:AwareDatetime,point_id:str|None=None,kind:str|None=None):
    with connect() as db:
        return db.execute("""SELECT *,extract(epoch FROM end_at-start_at) duration_s FROM data_issues
            WHERE site_id=%s AND end_at>=%s AND start_at<%s AND (%s::text IS NULL OR point_id=%s)
            AND (%s::text IS NULL OR kind=%s) ORDER BY start_at DESC,point_id,kind LIMIT 2000""",
            (SITE,start,end,point_id,point_id,kind,kind)).fetchall()


class Limits(Strict):
    warning:float=Field(ge=0,le=1)
    normal:float=Field(ge=0,le=1)

    @model_validator(mode="after")
    def check(self):
        if self.warning>=self.normal:
            raise ValueError("기준 순서 오류")
        return self


@manage.put("/limits")
def set_limits(item:Limits,actor=Depends(admin)):
    with connect() as db:
        db.execute("UPDATE quality_limits SET normal=%s,warning=%s WHERE site_id=%s",
                   (item.normal,item.warning,SITE))
        log(db,"*",actor,"수신률 기준 변경",item.model_dump())
    return item


class Correction(Strict):
    point_id:str
    ts:AwareDatetime
    value:float
    reason:str=Field(min_length=1,max_length=500)


@manage.post("/corrections")
def correct(item:Correction,actor=Depends(admin)):
    with connect() as db:
        get(db,item.point_id)
        if not db.execute("SELECT 1 FROM readings WHERE site_id=%s AND point_id=%s AND ts=%s",
                          (SITE,item.point_id,item.ts)).fetchone():
            raise HTTPException(404,"원본 없음")
        row=db.execute("""INSERT INTO corrections(site_id,point_id,ts,value,reason,actor)
            VALUES (%s,%s,%s,%s,%s,%s) RETURNING *""",
            (SITE,item.point_id,item.ts,item.value,item.reason,actor)).fetchone()
        enqueue(db,[item])
        db.execute("INSERT INTO quality_jobs VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                   (SITE,item.point_id,floor(item.ts,3600)))
    return row


@views.get("/interruptions")
def interruptions(start:AwareDatetime,end:AwareDatetime):
    """Group simultaneous failures without producing per-sensor gateway alerts."""
    if end<=start or end-start>timedelta(days=31):
        raise HTTPException(422,"31일 이내 구간을 선택하세요")
    with connect() as db:
        rows=db.execute("""SELECT i.point_id,i.start_at,i.end_at,i.kind,
            CASE WHEN p.spec->>'gateway_id' IN ('_direct','_mqtt') THEN 'push:'||p.point_id WHEN p.source='push' THEN 'push:'||(p.spec->>'gateway_id') WHEN p.source='bacnet' THEN 'bacnet-601' ELSE 'modbus-1' END AS device,
            date_trunc('hour',start_at) AS bucket
            FROM data_issues i JOIN points p USING (site_id,point_id)
            WHERE site_id=%s AND start_at<%s AND end_at>=%s
              AND kind IN ('missing','comm_error') ORDER BY start_at""",(SITE,end,start)).fetchall()
        statuses=db.execute("""SELECT received_at FROM gateway_status WHERE site_id=%s
            AND gateway_id=%s AND received_at BETWEEN %s AND %s ORDER BY received_at""",
            (SITE,GATEWAY,start-timedelta(seconds=125),end+timedelta(seconds=125))).fetchall()
    from bisect import bisect_left
    arrivals=[s["received_at"] for s in statuses]
    groups={}
    for r in rows:
        t=r["start_at"]
        i=bisect_left(arrivals,t-timedelta(seconds=125))
        gateway=i==len(arrivals) or arrivals[i]>t+timedelta(seconds=125)
        # gw-01 heartbeat gaps do not describe the independent HTTP senders.
        key=(r["bucket"],GATEWAY if gateway and not r["device"].startswith("push:") else r["device"])
        item=groups.setdefault(key,dict(start=t,end=r["end_at"],target=key[1],sensors=set()))
        item["end"]=max(item["end"],r["end_at"])
        item["sensors"].add(r["point_id"])
    for item in groups.values():
        item["sensors"]=sorted(item["sensors"])
        item["likely_cause"]=("PUSH 장비 또는 전송 경로 확인" if item["target"].startswith("push:")
                              else "게이트웨이 또는 인터넷" if item["target"]==GATEWAY
                              else "장치 통신" if len(item["sensors"])>1 else "센서")
    return list(groups.values())


@views.get("/readings.csv")
def csv_readings(start:AwareDatetime,end:AwareDatetime,point_id:str):
    from fastapi.responses import StreamingResponse
    import io
    import csv
    if end<=start or end-start>timedelta(days=31):
        raise HTTPException(422,"31일 이내 구간을 선택하세요")
    def stream():
        with connect() as db, db.cursor(name="download") as cursor:
            cursor.execute("""SELECT ts,raw_value,raw_quality,value,corrected FROM effective_readings
                WHERE site_id=%s AND point_id=%s AND ts>=%s AND ts<%s ORDER BY ts""",
                (SITE,point_id,start,end))
            yield "\ufeffpoint_id,ts,raw_value,raw_quality,value,보정여부\r\n"
            buf=io.StringIO()
            writer=csv.writer(buf)
            for row in cursor:
                writer.writerow([point_id,row["ts"].isoformat(),row["raw_value"],row["raw_quality"],
                                 row["value"],"보정" if row["corrected"] else "원본"])
                if buf.tell()>=65536:
                    yield buf.getvalue()
                    buf.seek(0)
                    buf.truncate()
            yield buf.getvalue()
    return StreamingResponse(stream(),media_type="text/csv",headers={
        "Content-Disposition":'attachment; filename="readings.csv"'})

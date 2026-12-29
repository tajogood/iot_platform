"""On-demand KST savings analysis for the paired demo HVAC power and energy meters."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import http.client
import json
import os
from typing import Literal
from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Query
from psycopg.types.json import Jsonb
from pydantic import Field

from contracts import Strict
from server.history import router
from server.ingest import connect
from server.quality import segments, versions
from server.registry import manage, admin, log
from server.rollups import KST, STEP, floor
from transport import SITE, POINT, ENERGY


def operating(db, pid, start, end):
    return [(a,b) for a,b,state,_ in segments(versions(db,pid,start,end),start,end)
            if state=="operating"]


def analyze(db, day, now):
    start=datetime.combine(day,time.min,KST)
    end=min(start+timedelta(days=1),floor(now,900))
    if start>now or day.year<2000:
        raise HTTPException(422,"지난 날짜 또는 오늘을 선택하세요")
    calendar=db.execute("SELECT kind,opens,closes FROM calendars WHERE site_id=%s AND day=%s",
                        (SITE,day)).fetchone()
    if calendar is None:
        calendar=dict(kind="closed" if day.weekday()==0 else "open",opens=time(9),closes=time(18))
    opening=datetime.combine(day,calendar["opens"],KST)
    closing=datetime.combine(day,calendar["closes"],KST)
    rule=db.execute("SELECT trip,hold_s FROM rules WHERE site_id=%s AND code='hvac'",(SITE,)).fetchone()
    threshold=Decimal(str(rule["trip"]))
    minimum=max(1,(rule["hold_s"]+899)//900)
    active=[operating(db,pid,start,end) for pid in (POINT,ENERGY)]
    rows=db.execute("""SELECT p.bucket,p.total/nullif(p.n,0) AS kw,p.slots,
            e.usage_sum,e.valid_deltas,e.slots AS meter_slots,e.n,
            (p.corrected OR e.corrected) AS corrected
        FROM readings_15m p JOIN readings_15m e USING(site_id,bucket)
        WHERE p.site_id=%s AND p.point_id=%s AND e.point_id=%s
        AND p.bucket>=%s AND p.bucket<%s ORDER BY p.bucket""",
        (SITE,POINT,ENERGY,start,end)).fetchall()
    by_time={row["bucket"]:row for row in rows}
    groups=[]
    run=[]
    outside=valid=0
    t=start
    while t<end:
        row=by_time.get(t)
        off=calendar["kind"]=="closed" or t+STEP<=opening or t>=closing
        outside+=int(off)
        usable=(off and row and row["slots"]>=720 and row["kw"] is not None
                and row["meter_slots"]==row["valid_deltas"]==row["n"]==15
                and row["usage_sum"] is not None and row["usage_sum"]>=0
                and all(any(a<=t and t+STEP<=b for a,b in windows) for windows in active))
        if usable:
            valid+=1
        if usable and row["kw"]>rule["trip"]:
            if not run:
                run=[]
                groups.append(run)
            run.append(row)
        else:
            run=[]
        t+=STEP
    periods=[]
    for run in groups:
        if len(run)<minimum:
            continue
        usage=sum(r["usage_sum"] for r in run)
        reference=threshold*len(run)/4
        if usage<=reference:
            continue
        periods.append(dict(start=run[0]["bucket"].astimezone(KST).isoformat(),
                            end=(run[-1]["bucket"]+STEP).astimezone(KST).isoformat(),
                            minutes=len(run)*15,kwh=str(usage),baseline=str(reference),
                            coverage=min(r["slots"] for r in run)/900,
                            corrected=any(r["corrected"] for r in run)))
    result=dict(day=day,off_minutes=outside*15,usable_minutes=valid*15,minimum=minimum*15,
                threshold=rule["trip"],closed=calendar["kind"]=="closed",advice=None)
    if not periods:
        return result
    usage=sum(Decimal(r["kwh"]) for r in periods)
    base=sum(Decimal(r["baseline"]) for r in periods)
    evidence=dict(day=day.isoformat(),threshold=rule["trip"],minimum=minimum*15,
                  closed=result["closed"],periods=periods,minutes=sum(r["minutes"] for r in periods),
                  kwh=str(usage),baseline=str(base),potential=str(usage-base))
    version=hashlib.sha256(json.dumps(evidence,sort_keys=True).encode()).hexdigest()
    saved=db.execute("""SELECT sentence,decision,actor,note,reviewed_at FROM advices
        WHERE site_id=%s AND day=%s AND version=%s""",(SITE,day,version)).fetchone() or {}
    result["advice"]=dict(evidence,version=version,**saved)
    return result


def facts(item):
    return dict(minutes=item["minutes"],kwh=item["kwh"],potential=item["potential"])


def sentences(values):
    # Validate the entire response including units, order and meaning. Reject extra claims.
    for lead in ("운영 시간 외","운영 일정 밖에서"):
        for action in ("냉난방 예약 시간을 확인하세요.","예약 종료 시각을 점검해 보세요.",
                       "행사 준비에 필요했던 가동인지 확인하세요."):
            yield (f"{lead} {values['minutes']}분 동안 냉난방 전력량은 {values['kwh']} kWh입니다. "
                   f"대기 기준을 초과한 양은 {values['potential']} kWh입니다. {action}")


def present(result,price=None):
    item=result["advice"]
    if item:
        item["source"]="ai" if item.get("sentence") else "template"
        item["sentence"]=item.get("sentence") or next(sentences(facts(item)))
        if price is not None:
            item["estimated_won"]=int((Decimal(item["potential"])*price).quantize(
                Decimal("1"),rounding=ROUND_HALF_UP))
            item["price"]=price
    return result


@router.get("/advices")
def read(day:date,price:Decimal|None=Query(None,gt=0,le=1000000,decimal_places=4)):
    with connect() as db:
        return present(analyze(db,day,datetime.now(KST)),price)


class Version(Strict):
    version:str=Field(pattern="^[0-9a-f]{64}$")


class Review(Version):
    decision:Literal["applied","deferred","dismissed"]
    note:str=Field(min_length=1,max_length=400)


def snapshot(db,day,version):
    item=analyze(db,day,datetime.now(KST))["advice"]
    if not item or item["version"]!=version:
        raise HTTPException(409,"계산 근거가 변경되었습니다. 다시 조회하세요")
    evidence={k:v for k,v in item.items() if k not in (
        "version","decision","note","actor","reviewed_at","sentence")}
    db.execute("""INSERT INTO advices(site_id,day,version,evidence) VALUES (%s,%s,%s,%s)
                  ON CONFLICT DO NOTHING""",(SITE,day,version,Jsonb(evidence)))
    return item


@manage.post("/advices/{day}/review")
def review(day:date,body:Review,actor=Depends(admin)):
    with connect() as db:
        snapshot(db,day,body.version)
        db.execute("""UPDATE advices SET decision=%s,note=%s,actor=%s,reviewed_at=now()
            WHERE site_id=%s AND day=%s AND version=%s""",
            (body.decision,body.note,actor,SITE,day,body.version))
        log(db,POINT,actor,"절약 안내 검토",dict(day=str(day),**body.model_dump()))
    return {"ok":True}


def reserve(db,month,limit,cost):
    if not 0<cost<=limit<=10**12:
        return False
    return db.execute("""INSERT INTO advice_budget VALUES (%s,%s,%s)
        ON CONFLICT(site_id,month) DO UPDATE
        SET reserved_won=advice_budget.reserved_won+excluded.reserved_won
        WHERE advice_budget.reserved_won+excluded.reserved_won<=%s RETURNING reserved_won""",
        (SITE,month,cost,limit)).fetchone() is not None


def generate(values):
    # A configured HTTPS chat-completions endpoint. No redirects, raw readings or site identifiers.
    url=urlsplit(os.environ["ADVICE_AI_URL"])
    if url.scheme!="https" or not url.hostname or url.username or url.query or url.fragment:
        raise ValueError("HTTPS 설정 확인 필요")
    payload=dict(model=os.environ["ADVICE_AI_MODEL"],max_tokens=160,messages=[
        dict(role="system",content=(
            "시설 담당자를 위한 한국어 절약 안내를 작성하세요. 제공된 값은 변환하거나 반올림하지 마세요. "
            "다음 구조만 사용하세요. [시작] {minutes}분 동안 냉난방 전력량은 {kwh} kWh입니다. "
            "대기 기준을 초과한 양은 {potential} kWh입니다. [제안] "
            "시작은 ‘운영 시간 외’ 또는 ‘운영 일정 밖에서’로 쓰세요. "
            "제안은 ‘예약 종료 시각을 점검해 보세요.’, ‘냉난방 예약 시간을 확인하세요.’, "
            "‘행사 준비에 필요했던 가동인지 확인하세요.’ 중 하나로 마무리하세요.")),
        dict(role="user",content=json.dumps(values))])
    conn=http.client.HTTPSConnection(url.hostname,url.port,timeout=5)
    try:
        conn.request("POST",url.path or "/",json.dumps(payload).encode(),{
            "Content-Type":"application/json","Authorization":"Bearer "+os.environ["ADVICE_AI_KEY"]})
        response=conn.getresponse()
        if response.status!=200:
            raise ValueError("발송 실패")
        return json.loads(response.read(32768))["choices"][0]["message"]["content"].strip()
    finally:
        conn.close()


@manage.post("/advices/{day}/sentence")
def sentence(day:date,body:Version,actor=Depends(admin)):
    with connect() as db:
        item=snapshot(db,day,body.version)
        if item.get("sentence"):
            return {"source":"cached"}
        if not all(os.getenv(k) for k in ("ADVICE_AI_URL","ADVICE_AI_KEY","ADVICE_AI_MODEL")):
            return {"source":"disabled"}
        try:
            limit=int(os.getenv("ADVICE_MONTHLY_WON","0"))
            cost=int(os.getenv("ADVICE_CALL_MAX_WON","0"))
        except ValueError:
            return {"source":"disabled"}
        if not reserve(db,datetime.now(KST).date().replace(day=1),limit,cost):
            return {"source":"budget"}
        log(db,POINT,actor,"절약 문장 요청",dict(day=str(day),reserved_won=cost))
    values=facts(item)
    try:
        text=generate(values)
    except Exception:
        return {"source":"unavailable"}
    if text not in sentences(values):
        return {"source":"rejected"}
    with connect() as db:
        db.execute("""UPDATE advices SET sentence=%s WHERE site_id=%s AND day=%s AND version=%s""",
                   (text,SITE,day,body.version))
    return {"source":"ai"}

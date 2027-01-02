"""Read-only alert feeds, audited operator actions and optional email delivery."""
from server import ops
import asyncio
from datetime import date, datetime, time, timedelta, timezone
from email.message import EmailMessage
import logging
import os
import smtplib
import ssl
from typing import Literal

from fastapi import Depends, HTTPException, Query
from pydantic import Field, model_validator
from psycopg.types.json import Jsonb

from contracts import Strict
from server.history import router
from server.ingest import connect
from server.registry import admin, log, manage, views
from server.rollups import KST
from server.rules import CUSTOM, TITLES, SAFETY, calendar, record_action
from transport import SITE


class Rule(Strict):
    trip: float
    release: float
    hold_s: int = Field(ge=0,le=86400)


class Day(Strict):
    kind: Literal["closed","open","event"]
    opens: time = time(9)
    closes: time = time(18)
    note: str = Field(default="",max_length=200)

    @model_validator(mode="after")
    def window(self):
        if self.opens.tzinfo or self.closes.tzinfo or self.opens>=self.closes:
            raise ValueError("한국 시간으로 같은 날의 개장과 폐장 시각을 입력하세요")
        return self


class Action(Strict):
    stage: Literal["acknowledged","acted","closed"]
    note: str = Field(min_length=1,max_length=500)


@router.get("/rules")
def list_rules():
    with connect() as db:
        return [dict(**r,title=TITLES[r["code"]]) for r in
                db.execute("SELECT * FROM rules WHERE site_id=%s ORDER BY code",(SITE,))]


@manage.put("/rules/{code}")
def edit_rule(code:str,rule:Rule,actor=Depends(admin)):
    if code not in TITLES or code in CUSTOM or code in SAFETY or code.startswith(("ops_","agent_")):
        raise HTTPException(422,"안전 접점은 즉시 알림으로 고정됩니다")
    if (rule.release<0 or rule.trip<=0 or
        (rule.release<=rule.trip if code=="exhibit" else rule.release>=rule.trip) or
        (code in ("silent","gateway") and rule.hold_s) or
        (code=="power" and rule.trip<=1)):
        raise HTTPException(422,"발생·해제 기준 또는 지속 시간을 확인하세요")
    with connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(417001)")
        db.execute("UPDATE rules SET trip=%s,release=%s,hold_s=%s WHERE site_id=%s AND code=%s",
                   (rule.trip,rule.release,rule.hold_s,SITE,code))
        db.execute("DELETE FROM rule_progress WHERE site_id=%s AND code=%s",(SITE,code))
        log(db,"*",actor,"규칙 변경",dict(code=code,**rule.model_dump()))
    return rule


@manage.put("/calendar/{day}")
def edit_calendar(day:date,entry:Day,actor=Depends(admin)):
    with connect() as db:
        db.execute("""INSERT INTO calendars VALUES (%s,%s,%s,%s,%s,%s)
            ON CONFLICT(site_id,day) DO UPDATE SET kind=excluded.kind,opens=excluded.opens,
              closes=excluded.closes,note=excluded.note""",
            (SITE,day,entry.kind,entry.opens,entry.closes,entry.note))
        log(db,"*",actor,"달력 변경",dict(day=str(day),**entry.model_dump(mode="json")))
    return entry


@views.get("/calendar")
def days(start:date,end:date):
    with connect() as db:
        return db.execute("SELECT * FROM calendars WHERE site_id=%s AND day>=%s AND day<%s ORDER BY day",
                          (SITE,start,end)).fetchall()


@router.get("/alerts")
def alerts(include_closed:bool=False,limit:int=Query(100,ge=1,le=500)):
    with connect() as db:
        rows=db.execute("""SELECT * FROM alerts WHERE site_id=%s AND (%s OR stage!='closed')
              ORDER BY (recovered_at IS NULL) DESC,opened_at DESC,id DESC LIMIT %s""",
              (SITE,include_closed,limit)).fetchall()
        collecting=db.execute("""SELECT target FROM rule_progress WHERE site_id=%s AND code='power'
            AND collecting ORDER BY target""",(SITE,)).fetchall()
    return dict(simulated=True,items=rows,collecting=[r["target"] for r in collecting])


@views.get("/alerts/{aid}")
@manage.get("/sensors/alarm-events/{aid}")
def detail(aid:int):
    with connect() as db:
        row=db.execute("SELECT * FROM alerts WHERE site_id=%s AND id=%s",(SITE,aid)).fetchone()
        if not row:
            raise HTTPException(404,"알림 없음")
        row["actions"]=db.execute("SELECT * FROM alert_actions WHERE alert_id=%s ORDER BY id",(aid,)).fetchall()
        row["delivery"]=db.execute("SELECT * FROM notification_jobs WHERE alert_id=%s ORDER BY tier",(aid,)).fetchall()
    return row


@manage.post("/alerts/{aid}/actions")
def act(aid:int,item:Action,actor=Depends(admin)):
    with connect() as db:
        row=db.execute("SELECT * FROM alerts WHERE site_id=%s AND id=%s FOR UPDATE",(SITE,aid)).fetchone()
        if not row:
            raise HTTPException(404,"알림 없음")
        if {"open":"acknowledged","acknowledged":"acted","acted":"closed"}.get(row["stage"])!=item.stage:
            raise HTTPException(409,"담당자 확인, 조치, 종료 순서를 확인하세요")
        if item.stage=="closed" and not row["recovered_at"]:
            raise HTTPException(409,"정상 복귀 후 종료할 수 있습니다")
        now=datetime.now(timezone.utc)
        db.execute("UPDATE alerts SET stage=%s,closed_at=%s WHERE id=%s",
                   (item.stage,now if item.stage=="closed" else None,aid))
        record_action(db,aid,item.stage,item.note,now,actor)
        db.execute("""UPDATE notification_jobs SET status='cancelled' WHERE alert_id=%s
                    AND status='pending'""",(aid,))
    return {"id":aid,"stage":item.stage}


def email(job,recipient):
    msg=EmailMessage()
    msg["From"]=os.environ["ALERT_FROM"]
    msg["To"]=recipient
    msg["Subject"]=f"[모의 자료] {job['title']} (#{job['alert_id']})"
    msg.set_content(f"모의 자료 · {job['target']}\n{job['title']}\n"
                    f"발생 {job['opened_at'].astimezone(KST):%Y-%m-%d %H:%M:%S} KST\n"
                    "법정 소방설비의 경보를 따르세요.")
    with smtplib.SMTP_SSL(os.environ["SMTP_HOST"],int(os.getenv("SMTP_PORT","465")),
                           context=ssl.create_default_context(),timeout=5) as smtp:
        if os.getenv("SMTP_USER"):
            smtp.login(os.environ["SMTP_USER"],os.environ["SMTP_PASSWORD"])
        smtp.send_message(msg)


def dispatch(db,now,send=email):
    job=db.execute("""SELECT j.*,a.target,a.title,a.code,a.opened_at,a.stage,a.recovered_at
        FROM notification_jobs j JOIN alerts a ON a.id=j.alert_id
        WHERE a.site_id=%s AND j.status='pending' AND j.due<=%s
        ORDER BY due LIMIT 1 FOR UPDATE OF j SKIP LOCKED""",(SITE,now)).fetchone()
    if not job:
        return False
    error=sent=None
    attempts=job["attempts"]
    due=job["due"]
    if job["stage"]!="open" or (job["code"] in (set(CUSTOM)|{"compound","agent_offline","agent_restart","agent_modbus","agent_ha"}) and job["recovered_at"] is not None):
        status="cancelled"
    elif os.getenv("ENABLE_DEMO_EMAIL")!="yes":
        status="disabled"
    else:
        try:
            attempts+=1
            if job["tier"]==2:
                recipient=os.environ["ALERT_ESCALATE_TO"]
            else:
                recipient=(os.getenv("ALERT_OFF_HOURS_TO") if not calendar(db,now) else None) or os.environ["ALERT_TO"]
            if not recipient:
                raise ValueError("수신자 미설정")
            send(job,recipient)
            status,sent="sent",now
        except Exception as exc:
            status="pending" if attempts<5 else "failed"
            error=type(exc).__name__
            due=now+timedelta(seconds=30*2**(attempts-1))
    db.execute("""UPDATE notification_jobs SET status=%s,attempts=%s,due=%s,last_error=%s,
               sent_at=%s WHERE alert_id=%s AND tier=%s""",
               (status,attempts,due,error,sent,job["alert_id"],job["tier"]))
    return True


def deliver():
    with connect() as db:
        return dispatch(db,datetime.now(timezone.utc))


async def worker():
    while True:
        try:
            queued=await asyncio.to_thread(deliver)
            ops.beat("delivery")
        except Exception:
            logging.exception("발송 대기열 처리 실패")
            queued=False
        await asyncio.sleep(0.1 if queued else 2)


class SensorLimits(Strict):
    revision: int = Field(ge=0)
    upper: Rule | None = None
    lower: Rule | None = None


@manage.put("/sensors/{pid}/thresholds")
def set_thresholds(pid:str, limits:SensorLimits, actor=Depends(admin)):
    hi,lo=limits.upper,limits.lower
    if hi and hi.release>=hi.trip:
        raise HTTPException(422,"상한 복귀값은 상한 발생값보다 작아야 합니다")
    if lo and lo.release<=lo.trip:
        raise HTTPException(422,"하한 복귀값은 하한 발생값보다 커야 합니다")
    if hi and lo and lo.release>hi.release:
        raise HTTPException(422,"하한 복귀값과 상한 복귀값 사이에 정상 구간이 필요합니다")
    config=limits.model_dump(exclude={"revision"})
    with connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(417001)")
        point=db.execute("SELECT spec FROM points WHERE site_id=%s AND point_id=%s FOR SHARE",
                         (SITE,pid)).fetchone()
        if not point:
            raise HTTPException(404,"센서를 찾을 수 없습니다")
        if point["spec"]["unit"]=="bool" or point["spec"]["source"]=="contact":
            raise HTTPException(422,"접점 신호에는 숫자 임계치를 적용할 수 없습니다")
        prev=db.execute("SELECT revision,config FROM sensor_thresholds WHERE site_id=%s AND point_id=%s",
                        (SITE,pid)).fetchone()
        if limits.revision!=(prev["revision"] if prev else 0):
            raise HTTPException(409,"다른 작업자가 기준을 변경했습니다. 새로고침하세요")
        old=prev["config"] if prev else {}
        if prev and old==config:
            return {"revision":limits.revision}
        db.execute("""INSERT INTO sensor_thresholds(site_id,point_id,revision,config)
            VALUES (%s,%s,%s,%s) ON CONFLICT(site_id,point_id) DO UPDATE SET
            config=excluded.config,revision=excluded.revision,updated_at=clock_timestamp()""",
            (SITE,pid,limits.revision+1,Jsonb(config)))
        for code in CUSTOM:
            if old.get(code)==config.get(code):
                continue
            db.execute("DELETE FROM rule_progress WHERE site_id=%s AND target=%s AND code=%s",
                       (SITE,pid,code))
            ended=db.execute("""UPDATE alerts SET recovered_at=greatest(clock_timestamp(),opened_at),
                detail=detail || '{"end_reason":"규칙 변경"}'::jsonb
                WHERE site_id=%s AND target=%s AND code=%s AND recovered_at IS NULL
                RETURNING id,recovered_at""",(SITE,pid,code)).fetchone()
            if ended:
                record_action(db,ended["id"],"recovered","규칙 변경으로 판정 종료",ended["recovered_at"],actor)
        log(db,pid,actor,"센서 알림 기준 변경",dict(before=old,after=config))
    return {"revision":limits.revision+1}

"""Evaluate binary output rules inside the authenticated gateway poll transaction."""
from datetime import timedelta
from typing import Literal
from uuid import UUID, uuid4

from fastapi import Depends, HTTPException
from psycopg.types.json import Jsonb
from pydantic import Field

from contracts import Strict
from server.controls import Output, gateway
from server.ingest import connect
from server.registry import admin, log, manage
from server.rollups import KST
from transport import SITE


class Threshold(Strict):
    mode: Literal["sensor"]
    point_id: str = Field(min_length=1,max_length=150)
    low: float
    high: float
    on_high: bool


class Schedule(Strict):
    mode: Literal["schedule"]
    start: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    end: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")


class Rule(Strict):
    output: Output
    condition: Threshold | Schedule
    interval: int = Field(ge=5,le=86400)


class Action(Strict):
    version: UUID
    action: Literal["enable","pause","delete"]


def snapshot(db,gid):
    rules=db.execute("""SELECT channel,version,config,enabled,message,actor FROM output_rules
        WHERE site_id=%s AND gateway_id=%s ORDER BY channel""",(SITE,gid)).fetchall()
    sensors=db.execute("""SELECT point_id,name,spec->>'unit' AS unit FROM points
        WHERE site_id=%s AND spec->>'gateway_id'=%s AND state='operating' ORDER BY name""",
        (SITE,gid)).fetchall()
    return dict(rules=rules,sensors=sensors)


def check(db,gid,row,config):
    if not row["ready"] or config["output"] not in row["outputs"]:
        raise HTTPException(409,"제어 연결과 출력 목록을 확인하세요")
    c=config["condition"]
    if c["mode"]=="schedule":
        if c["start"]==c["end"]:
            raise HTTPException(422,"켜는 시각과 끄는 시각을 다르게 지정하세요")
    else:
        if c["low"]>=c["high"]:
            raise HTTPException(422,"하한은 상한보다 작아야 합니다")
        sensor=db.execute("""SELECT revision,spec->>'unit' AS unit FROM points WHERE site_id=%s
            AND point_id=%s AND spec->>'gateway_id'=%s AND state='operating' FOR SHARE""",
            (SITE,c["point_id"],gid)).fetchone()
        if not sensor or ("revision" in c and c["revision"]!=sensor["revision"]):
            raise HTTPException(409,"운영 센서가 변경되었습니다. 규칙을 다시 등록하세요")
        c.update(sensor)


@manage.post("/gateways/{gid}/commands/rules")
def create(gid:str,item:Rule,actor=Depends(admin)):
    config=item.model_dump()
    with connect() as db:
        check(db,gid,gateway(db,gid,True),config)
        row=db.execute("""INSERT INTO output_rules(site_id,gateway_id,channel,version,config,actor)
            VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING version""",
            (SITE,gid,item.output.channel,uuid4(),Jsonb(config),actor)).fetchone()
        if not row:
            raise HTTPException(409,"이 채널에 이미 규칙이 있습니다")
        log(db,"gateway:"+gid,actor,"자동제어 규칙 저장",config)
        return row


def pause(db,gid,message,channel=None):
    db.execute("""UPDATE output_rules SET enabled=false,message=%s,version=gen_random_uuid()
        WHERE site_id=%s AND gateway_id=%s AND enabled AND (%s::text IS NULL OR channel=%s)""",
        (message,SITE,gid,channel,channel))


@manage.post("/gateways/{gid}/commands/rules/change")
def change(gid:str,item:Action,actor=Depends(admin)):
    with connect() as db:
        gw=gateway(db,gid,True)
        rule=db.execute("SELECT * FROM output_rules WHERE site_id=%s AND gateway_id=%s AND version=%s",
                        (SITE,gid,item.version)).fetchone()
        if not rule:
            raise HTTPException(409,"규칙을 새로고침하세요")
        channel=rule["channel"]
        if item.action=="enable":
            if rule["enabled"]:
                raise HTTPException(409,"이미 활성화된 규칙입니다")
            check(db,gid,gw,rule["config"])
            if db.execute("""SELECT 1 FROM control_commands WHERE site_id=%s AND gateway_id=%s
                AND channel=%s AND status IN ('queued','sent') AND expires_at>clock_timestamp()""",
                (SITE,gid,channel)).fetchone():
                raise HTTPException(409,"처리 중인 명령을 먼저 확인하세요")
            db.execute("""UPDATE output_rules SET version=%s,enabled=true,actor=%s,
                activated_at=clock_timestamp(),message='평가 대기',last_command=NULL
                WHERE site_id=%s AND gateway_id=%s AND channel=%s""",(uuid4(),actor,SITE,gid,channel))
        elif item.action=="pause":
            pause(db,gid,"관리자 중지",channel)
        else:
            if rule["enabled"]:
                raise HTTPException(409,"규칙을 먼저 중지하세요")
            db.execute("DELETE FROM output_rules WHERE site_id=%s AND gateway_id=%s AND channel=%s",
                       (SITE,gid,channel))
        log(db,"gateway:"+gid,actor,"자동제어 "+item.action,rule["config"])
        return {"ok":True}


def decide(c,now,sample,activated):
    if c["mode"]=="schedule":
        minute=now.astimezone(KST).strftime("%H:%M")
        start,end=c["start"],c["end"]
        desired=start<=minute<end if start<end else minute>=start or minute<end
        return desired,f"매일 {start}~{end} KST"
    if not sample or sample["ts"] is None or sample["ts"]<activated or sample["received_at"]<activated:
        return None,"활성화 이후 측정 대기"
    limit=timedelta(seconds=max(15,min(300,3*sample["period"])))
    if not now-limit<=sample["ts"]<=now or sample["received_at"]<now-limit:
        return None,"측정 지연 · 제어 보류"
    value=sample["value"]
    if sample["quality"]!="good" or value is None:
        return None,"품질 이상 · 제어 보류"
    if c["low"]<value<c["high"]:
        return None,"상하한 사이 · 유지"
    desired=c["on_high"] if value>=c["high"] else not c["on_high"]
    return desired,f"{c['point_id']} {value} {c['unit']}"


def evaluate(db,gid,outputs):
    rules=db.execute("""SELECT r.*,m.status,m.desired,m.created_at,m.expires_at
        FROM output_rules r LEFT JOIN control_commands m ON m.command_id=r.last_command
        WHERE r.site_id=%s AND r.gateway_id=%s AND r.enabled""",(SITE,gid)).fetchall()
    if not rules:
        return
    now=db.execute("SELECT clock_timestamp() AS t").fetchone()["t"]
    for r in rules:
        config=r["config"]
        channel=r["channel"]
        output=config["output"]
        if output not in outputs:
            pause(db,gid,"출력 변경 · 중지",channel)
            continue
        if r["status"] in ("failed","cancelled") or (r["status"]=="sent" and r["expires_at"]<=now):
            pause(db,gid,"결과 이상 · 현장 확인 필요",channel)
            continue
        if r["status"] in ("queued","sent"):
            continue
        c=config["condition"]
        sample=None
        if c["mode"]=="sensor":
            sample=db.execute("""SELECT (p.spec->>'interval_s')::int AS period,
                v.ts,v.received_at,v.value,v.quality FROM points p LEFT JOIN LATERAL
                (SELECT ts,received_at,value,quality FROM readings WHERE site_id=p.site_id
                AND point_id=p.point_id ORDER BY ts DESC LIMIT 1) v ON true
                WHERE p.site_id=%s AND p.point_id=%s AND p.revision=%s AND p.state='operating'
                AND p.spec->>'gateway_id'=%s FOR SHARE OF p""",(SITE,c["point_id"],c["revision"],gid)).fetchone()
            if not sample:
                pause(db,gid,"센서 변경 · 중지",channel)
                continue
        desired,message=decide(c,now,sample,r["activated_at"])
        cid=r["last_command"]
        if desired is not None:
            if desired==r["desired"]:
                message="마지막 명령과 동일 · 유지"
            elif cid and now-r["created_at"]<timedelta(seconds=config["interval"]):
                message="최소 전환 간격 대기"
            else:
                cid=uuid4()
                db.execute("""INSERT INTO control_commands
                    (site_id,gateway_id,channel,command_id,label,kind,desired,actor,reason)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (SITE,gid,channel,cid,output["name"],output["kind"],desired,r["actor"],"자동 · "+message))
                message="자동 명령 전달"
        if message!=r["message"] or cid!=r["last_command"]:
            db.execute("""UPDATE output_rules SET message=%s,last_command=%s
                WHERE site_id=%s AND gateway_id=%s AND channel=%s""",(message,cid,SITE,gid,channel))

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


class Compound(Strict):
    mode: Literal["compound"]
    operator: Literal["and","or"]
    terms: list[Threshold] = Field(min_length=2,max_length=8)


class Schedule(Strict):
    days: list[int] = Field(default_factory=lambda:list(range(7)),min_length=1,max_length=7)
    mode: Literal["schedule"]
    start: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    end: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")


class Position(Strict):
    x: int = Field(ge=0,le=1600)
    y: int = Field(ge=0,le=2400)


class Rule(Strict):
    layout: list[Position] = Field(default_factory=list,max_length=18)
    output: Output
    additional: list[Output] = Field(default_factory=list,max_length=7)
    hold: int = Field(default=0,ge=0,le=3600)
    condition: Threshold | Schedule | Compound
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


def targets(config):
    return [config["output"],*config.get("additional",[])]


def terms(c):
    return c["terms"] if c["mode"]=="compound" else [c]


def validate(config):
    outputs=targets(config)
    if len({o["channel"] for o in outputs})!=len(outputs):
        raise HTTPException(422,"중복 출력이 있습니다")
    c=config["condition"]
    if c["mode"]=="schedule":
        days=c.get("days",list(range(7)))
        if len(set(days))!=len(days) or not set(days)<=set(range(7)) or c["start"]==c["end"]:
            raise HTTPException(422,"요일과 시작·종료 시각을 확인하세요")
        if config.get("hold"):
            raise HTTPException(422,"지속시간은 센서 규칙에만 적용됩니다")
        return
    if len({t["point_id"] for t in terms(c)})!=len(terms(c)):
        raise HTTPException(422,"센서를 중복 선택할 수 없습니다")
    if any(t["low"]>=t["high"] for t in terms(c)):
        raise HTTPException(422,"하한은 상한보다 작아야 합니다")


def check(db,gid,row,config):
    validate(config)
    if not row["ready"] or any(o not in row["outputs"] for o in targets(config)):
        raise HTTPException(409,"제어 연결과 출력 목록을 확인하세요")
    if config["condition"]["mode"]=="schedule":
        return
    for c in terms(config["condition"]):
        sensor=db.execute("""SELECT revision,spec->>'unit' AS unit FROM points WHERE site_id=%s
            AND point_id=%s AND spec->>'gateway_id'=%s AND state='operating' FOR SHARE""",
            (SITE,c["point_id"],gid)).fetchone()
        if not sensor or ("revision" in c and c["revision"]!=sensor["revision"]):
            raise HTTPException(409,"운영 센서가 변경되었습니다. 규칙을 다시 등록하세요")
        c.update(sensor)


def store_rule(gid,item,actor,previous=None):
    config=item.model_dump()
    with connect() as db:
        check(db,gid,gateway(db,gid,True),config)
        if previous is not None:
            # Replacing a paused rule and reserving all its outputs are one transaction.
            old=db.execute("""DELETE FROM output_rules WHERE site_id=%s AND gateway_id=%s
                AND version=%s AND NOT enabled RETURNING config""",(SITE,gid,previous)).fetchone()
            if not old:
                raise HTTPException(409,"규칙이 변경되었거나 활성 상태입니다. 다시 열어 주세요")
        occupied=db.execute("SELECT config FROM output_rules WHERE site_id=%s AND gateway_id=%s",
                            (SITE,gid)).fetchall()
        used={o["channel"] for r in occupied for o in targets(r["config"])}
        if any(o["channel"] in used for o in targets(config)):
            raise HTTPException(409,"다른 규칙에서 사용 중인 출력입니다")
        row=db.execute("""INSERT INTO output_rules(site_id,gateway_id,channel,version,config,actor)
            VALUES(%s,%s,%s,%s,%s,%s) RETURNING version""",
            (SITE,gid,item.output.channel,uuid4(),Jsonb(config),actor)).fetchone()
        log(db,"gateway:"+gid,actor,"자동제어 규칙 수정" if previous else "자동제어 규칙 저장",config)
        return row


@manage.post("/gateways/{gid}/commands/rules")
def create(gid:str,item:Rule,actor=Depends(admin)):
    return store_rule(gid,item,actor)


@manage.put("/gateways/{gid}/commands/rules/{version}")
def replace(gid:str,version:UUID,item:Rule,actor=Depends(admin)):
    return store_rule(gid,item,actor,version)


def pause(db,gid,message,channel=None):
    db.execute("""UPDATE output_rules SET enabled=false,message=%s,version=gen_random_uuid()
        WHERE site_id=%s AND gateway_id=%s AND enabled AND (%s::text IS NULL OR channel=%s
        OR config->'additional' @> %s)""",
        (message,SITE,gid,channel,channel,Jsonb([{"channel":channel}])))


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
                AND channel=ANY(%s) AND status IN ('queued','sent') AND expires_at>clock_timestamp()""",
                (SITE,gid,[o["channel"] for o in targets(rule["config"])] )).fetchone():
                raise HTTPException(409,"처리 중인 명령을 먼저 확인하세요")
            db.execute("""UPDATE output_rules SET version=%s,enabled=true,actor=%s,
                activated_at=clock_timestamp(),message='평가 대기',last_command=NULL,additional_commands='{}',
                pending_target=NULL,pending_since=NULL,evaluated_at=NULL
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


def scheduled(c,weekday,minute):
    start,end=c["start"],c["end"]
    if start>end and minute<end:
        weekday=(weekday-1)%7
    inside=start<=minute<end if start<end else minute>=start or minute<end
    return inside and weekday in c.get("days",range(7))


def decide(c,values):
    votes=[]
    for term in terms(c):
        value=values[term["point_id"]]
        votes.append(term["on_high"] if value>=term["high"] else
                     not term["on_high"] if value<=term["low"] else None)
    # A value in the deadband casts no vote. OFF is the dual of the ON condition.
    if c.get("operator")=="or":
        return True if True in votes else None if None in votes else False
    return False if False in votes else None if None in votes else True


class Simulation(Strict):
    rule: Rule
    values: dict[str,float] = Field(default_factory=dict,max_length=8)
    weekday: int = Field(default=0,ge=0,le=6)
    minute: str = Field(default="00:00",pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    elapsed: int = Field(default=0,ge=0,le=86400)


@manage.post("/gateways/{gid}/commands/rules/preview")
def preview(gid:str,item:Simulation):
    config=item.rule.model_dump()
    with connect() as db:
        check(db,gid,gateway(db,gid),config)
    c=config["condition"]
    if c["mode"]=="schedule":
        target=scheduled(c,item.weekday,item.minute)
    else:
        if set(item.values)!={t["point_id"] for t in terms(c)}:
            raise HTTPException(422,"각 센서의 가상 측정값을 입력하세요")
        target=decide(c,item.values)
    wait=max(0,item.rule.hold-item.elapsed) if target is not None else 0
    return dict(target=target,wait=wait,channels=[o["channel"] for o in targets(config)])


def condition(db,gid,c,now,activated):
    if c["mode"]=="schedule":
        local=now.astimezone(KST)
        return scheduled(c,local.weekday(),local.strftime("%H:%M")),f"{c['start']}~{c['end']} KST"
    values={}
    for t in terms(c):
        pid=t["point_id"]
        sample=db.execute("""SELECT (p.spec->>'interval_s')::int AS period,
            v.ts,v.received_at,v.value,v.quality FROM points p LEFT JOIN LATERAL
            (SELECT ts,received_at,value,quality FROM readings WHERE site_id=p.site_id
            AND point_id=p.point_id ORDER BY ts DESC LIMIT 1) v ON true
            WHERE p.site_id=%s AND p.point_id=%s AND p.revision=%s AND p.state='operating'
            AND p.spec->>'gateway_id'=%s FOR SHARE OF p""",(SITE,pid,t["revision"],gid)).fetchone()
        if not sample:
            return None,None
        if sample["ts"] is None or min(sample["ts"],sample["received_at"])<activated:
            return None,pid+" · 활성화 이후 측정 대기"
        limit=timedelta(seconds=max(15,min(300,3*sample["period"])))
        if not now-limit<=sample["ts"]<=now or sample["received_at"]<now-limit:
            return None,pid+" · 측정 지연 · 제어 보류"
        if sample["quality"]!="good" or sample["value"] is None:
            return None,pid+" · 품질 이상 · 제어 보류"
        values[pid]=sample["value"]
    target=decide(c,values)
    if target is None:
        return None,"상하한 사이 · 유지"
    return target,c.get("operator","").upper()+" "+", ".join(f"{k}={v}" for k,v in values.items())


def evaluate(db,gid,outputs):
    rules=db.execute("""SELECT r.*,m.desired,m.created_at FROM output_rules r
        LEFT JOIN control_commands m ON m.command_id=r.last_command
        WHERE r.site_id=%s AND r.gateway_id=%s AND r.enabled""",(SITE,gid)).fetchall()
    if not rules:
        return
    now=db.execute("SELECT clock_timestamp() AS t").fetchone()["t"]
    for r in rules:
        config=r["config"]
        channel=r["channel"]
        group=targets(config)
        if any(o not in outputs for o in group):
            pause(db,gid,"출력 변경 · 중지",channel)
            continue
        ids=[r["last_command"],*r["additional_commands"]] if r["last_command"] else []
        if ids:
            results=db.execute("""SELECT status,expires_at FROM control_commands
                WHERE site_id=%s AND gateway_id=%s AND command_id=ANY(%s)""",(SITE,gid,ids)).fetchall()
            if len(results)!=len(ids) or any(x["status"]!="success" and
                    (x["status"] not in ("queued","sent") or x["expires_at"]<=now) for x in results):
                pause(db,gid,"결과 이상 · 현장 확인 필요",channel)
                continue
            if any(x["status"]!="success" for x in results):
                continue
        desired,message=condition(db,gid,config["condition"],now,r["activated_at"])
        if message is None:
            pause(db,gid,"센서 변경 · 중지",channel)
            continue
        since=None
        if desired is not None and desired==r["desired"]:
            message="마지막 명령과 동일 · 유지"
        elif desired is not None:
            since=now
            if (desired==r["pending_target"] and r["pending_since"] and
                    now-r["evaluated_at"]<=timedelta(seconds=15)):
                since=r["pending_since"]
            hold=config.get("hold",0)
            if now-since<timedelta(seconds=hold):
                message=f"조건 지속 대기 · {int((now-since).total_seconds())}/{hold}초"
            elif ids and now-r["created_at"]<timedelta(seconds=config["interval"]):
                message="최소 전환 간격 대기"
            else:
                ids=[]
                for output in group:
                    cid=uuid4()
                    db.execute("""INSERT INTO control_commands
                        (site_id,gateway_id,channel,command_id,label,kind,desired,actor,reason)
                        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (SITE,gid,output["channel"],cid,output["name"],output["kind"],desired,
                         r["actor"],"자동 · "+message))
                    ids.append(cid)
                message="자동 명령 전달"
                since=None
        if since or r["pending_since"] or message!=r["message"] or (ids and ids[0]!=r["last_command"]):
            db.execute("""UPDATE output_rules SET message=%s,last_command=%s,additional_commands=%s,
                pending_since=%s,pending_target=%s,evaluated_at=%s
                WHERE site_id=%s AND gateway_id=%s AND channel=%s""",
                (message,ids[0] if ids else None,ids[1:],since,desired if since else None,now,SITE,gid,channel))

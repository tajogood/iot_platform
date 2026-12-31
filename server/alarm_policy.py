"""Two sensor conditions with three-valued logic. Missing readings cannot clear alarms."""
from datetime import datetime, timezone
from typing import Literal

from fastapi import Depends, HTTPException
from psycopg.types.json import Jsonb
from pydantic import Field

from contracts import Strict
from server.ingest import connect
from server.registry import admin, log, manage
from transport import SITE

BASE="/sensors/alarm-policies"


class Condition(Strict):
    pid: str = Field(min_length=1,max_length=150)
    op: Literal["gt","lt"]
    value: float


class Policy(Strict):
    name: str = Field(min_length=1,max_length=60)
    level: Literal["긴급","경고","주의"]
    mode: Literal["all","any"]
    terms: list[Condition] = Field(min_length=2,max_length=2)
    hold: int = Field(ge=0,le=86400)
    repeat: int = Field(ge=0,le=1440)


@manage.get(BASE)
def catalog():
    with connect() as db:
        rules=db.execute("SELECT id,config FROM alarm_policies WHERE site_id=%s ORDER BY id",(SITE,)).fetchall()
        points=db.execute("""SELECT point_id,name,spec->>'unit' AS unit FROM points
            WHERE site_id=%s AND state='operating' AND spec->>'unit'!='bool' ORDER BY name""",(SITE,)).fetchall()
        return dict(rules=rules,points=points)


@manage.post(BASE)
def create(policy:Policy,actor=Depends(admin)):
    with connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(417001)")
        ids=[t.pid for t in policy.terms]
        rows=db.execute("""SELECT point_id FROM points WHERE site_id=%s AND point_id=ANY(%s)
            AND state='operating' AND spec->>'unit'!='bool' FOR SHARE""",(SITE,ids)).fetchall()
        if len(rows)!=2:
            raise HTTPException(422,"운영 중인 숫자 센서 두 개를 선택하세요")
        config=policy.model_dump()
        row=db.execute("""INSERT INTO alarm_policies(site_id,name,config) VALUES (%s,%s,%s)
            ON CONFLICT DO NOTHING RETURNING id""",(SITE,policy.name,Jsonb(config))).fetchone()
        if not row:
            raise HTTPException(409,"이미 사용 중인 규칙 이름입니다")
        log(db,"alarm:"+str(row["id"]),actor,"복합 규칙 추가",config)
        return row


@manage.delete(BASE+"/{rid}")
def remove(rid:int,actor=Depends(admin)):
    from server.rules import signal
    with connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(417001)")
        row=db.execute("DELETE FROM alarm_policies WHERE site_id=%s AND id=%s RETURNING config",(SITE,rid)).fetchone()
        if not row:
            raise HTTPException(404,"이미 삭제된 규칙입니다")
        target="alarm:"+str(rid)
        db.execute("""UPDATE alerts SET detail=detail || '{"end_reason":"규칙 삭제"}'::jsonb
            WHERE site_id=%s AND code='compound' AND target=%s AND recovered_at IS NULL""",(SITE,target))
        signal(db,"compound",target,False,datetime.now(timezone.utc),{"reason":"규칙 삭제"})
        log(db,target,actor,"복합 규칙 삭제",row["config"])
        return {"id":rid}


def decide(config,values):
    votes=[]
    for t in config["terms"]:
        v=values.get(t["pid"])
        votes.append(None if v is None else v>t["value"] if t["op"]=="gt" else v<t["value"])
    decisive=config["mode"]=="any"
    if decisive in votes:
        return decisive
    return None if None in votes else not decisive


def evaluate_policies(db,now,points,signal):
    policies=db.execute("SELECT * FROM alarm_policies WHERE site_id=%s",(SITE,)).fetchall()
    if not policies:
        return
    ids=list({t["pid"] for r in policies for t in r["config"]["terms"]})
    rows=db.execute("""SELECT p.pid,r.ts,r.value,r.quality FROM unnest(%s::text[]) p(pid)
        CROSS JOIN LATERAL (SELECT ts,value,quality FROM readings WHERE site_id=%s AND point_id=p.pid
        ORDER BY ts DESC LIMIT 1) r""",(ids,SITE)).fetchall()
    values={}
    for r in rows:
        p=points.get(r["pid"])
        if (p and p["state"]=="operating" and r["quality"]=="good" and r["ts"]>=p["effective_at"]
                and 0<=(now-r["ts"]).total_seconds()<=max(15,3*p["spec"]["interval_s"])):
            values[r["pid"]]=r["value"]
    for row in policies:
        config=row["config"]
        state=decide(config,values)
        since=(row["since_ts"] or now) if state else None
        if since!=row["since_ts"]:
            db.execute("UPDATE alarm_policies SET since_ts=%s WHERE id=%s",(since,row["id"]))
        if state is False or (since and (now-since).total_seconds()>=config["hold"]):
            signal(db,"compound","alarm:"+str(row["id"]),state,now,
                   {**config,"values":{t["pid"]:values.get(t["pid"]) for t in config["terms"]}})

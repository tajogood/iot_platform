"""Durable sequential delivery through the existing authenticated agent job channel."""
import asyncio
import logging
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, HTTPException
from psycopg.types.json import Jsonb
from pydantic import Field

from contracts import Strict
from gateway.remote import VERSION
from server.ingest import connect
from server.registry import admin, log, manage
from server.remote import Health, Task, enqueue, snapshot
from transport import SITE, GATEWAY

Name=Annotated[str,Field(min_length=1,max_length=60)]
Member=Annotated[str,Field(pattern=r"^[a-z][a-z0-9_-]{1,47}$")]
Reason=Annotated[str,Field(min_length=1,max_length=120)]
ACTIVE=("running","paused","stopping")


class Group(Strict):
    name: Name
    members: list[Member] = Field(min_length=1,max_length=100)
    revision: int = Field(ge=0)


class Start(Strict):
    name: Name
    revision: int = Field(ge=1)
    action: Literal["configure","update"]
    target: str
    reason: Reason


class Command(Strict):
    op: Literal["pause","resume","stop","retry"]
    reason: Reason


def lock(db):
    db.execute("SELECT pg_advisory_xact_lock(417027)")


@manage.get("/gateways/fleet")
def overview():
    with connect() as db:
        groups=db.execute("SELECT name,members,revision FROM fleet_groups WHERE site_id=%s ORDER BY name",(SITE,)).fetchall()
        runs=db.execute("""SELECT id,name,actor,reason,action,target,items,state,created,parent
            FROM fleet_runs WHERE site_id=%s ORDER BY created DESC LIMIT 20""",(SITE,)).fetchall()
        return dict(groups=groups,runs=runs,version=VERSION)


@manage.post("/gateways/fleet/groups")
def save(group:Group,actor=Depends(admin)):
    with connect() as db:
        lock(db)
        rows=db.execute("SELECT gateway_id FROM push_gateways WHERE site_id=%s AND gateway_id=ANY(%s)",
                        (SITE,group.members)).fetchall()
        if len(rows)!=len(group.members) or GATEWAY in group.members:
            raise HTTPException(422,"중복 없이 등록된 HTTP 게이트웨이를 선택하세요")
        if group.revision:
            result=db.execute("""UPDATE fleet_groups SET members=%s,revision=revision+1
                WHERE site_id=%s AND name=%s AND revision=%s RETURNING revision""",
                (group.members,SITE,group.name,group.revision)).fetchone()
        else:
            result=db.execute("""INSERT INTO fleet_groups(site_id,name,members) VALUES(%s,%s,%s)
                ON CONFLICT DO NOTHING RETURNING revision""",(SITE,group.name,group.members)).fetchone()
        if not result:
            raise HTTPException(409,"동일한 그룹 이름 또는 변경된 그룹입니다. 다시 선택하세요.")
        log(db,"fleet:"+group.name,actor,"배포 그룹 저장",group.model_dump())
        return result


def create_run(db,name,action,target,reason,actor,members,parent=None):
    if db.execute("SELECT 1 FROM fleet_runs WHERE site_id=%s AND state=ANY(%s)",(SITE,list(ACTIVE))).fetchone():
        raise HTTPException(409,"진행 중인 배포가 있습니다")
    if target not in (("10","30","60") if action=="configure" else (VERSION,)):
        raise HTTPException(409,"배포 대상 버전 또는 주기를 다시 확인하세요")
    items=[]
    for gid in members:
        row=snapshot(db,gid)
        h=(row or {}).get("health") or {}
        items.append(dict(gid=gid,status="queued",boot=h.get("boot"),previous=h.get("period"),version=h.get("version")))
    run=db.execute("""INSERT INTO fleet_runs(site_id,name,actor,reason,action,target,items,parent)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (SITE,name,actor,reason,action,target,Jsonb(items),parent)).fetchone()
    log(db,"fleet:"+str(run["id"]),actor,"순차 배포 요청",
        dict(name=name,action=action,target=target,reason=reason,members=members,parent=str(parent) if parent else None))
    return run


@manage.post("/gateways/fleet/runs")
def start(item:Start,actor=Depends(admin)):
    with connect() as db:
        lock(db)
        group=db.execute("SELECT members FROM fleet_groups WHERE site_id=%s AND name=%s AND revision=%s",
                         (SITE,item.name,item.revision)).fetchone()
        if not group:
            raise HTTPException(409,"그룹 구성이 변경되었습니다. 다시 선택하세요.")
        return create_run(db,item.name,item.action,item.target,item.reason,actor,group["members"])


@manage.post("/gateways/fleet/runs/{rid}")
def control(rid:UUID,item:Command,actor=Depends(admin)):
    with connect() as db:
        lock(db)
        run=db.execute("SELECT * FROM fleet_runs WHERE site_id=%s AND id=%s FOR UPDATE",(SITE,rid)).fetchone()
        if not run:
            raise HTTPException(404,"배포를 찾을 수 없습니다")
        if item.op=="retry" and run["state"] not in ACTIVE:
            failed=[r["gid"] for r in run["items"] if r["status"]=="failed"]
            if not failed:
                raise HTTPException(409,"실패한 장비가 없습니다")
            return create_run(db,run["name"],run["action"],run["target"],item.reason,actor,failed,rid)
        state={("running","pause"):"paused",("paused","resume"):"running",
               ("running","stop"):"stopping",("paused","stop"):"stopping"}.get((run["state"],item.op))
        if not state:
            raise HTTPException(409,"배포 상태가 변경되었습니다")
        db.execute("UPDATE fleet_runs SET state=%s WHERE id=%s",(state,rid))
        log(db,"fleet:"+str(rid),actor,"배포 상태 변경",item.model_dump())
        return dict(state=state)


def dispatch(db,run,item):
    gid=item["gid"]
    if not db.execute("""SELECT 1 FROM push_gateways WHERE site_id=%s AND gateway_id=%s
                         AND enabled FOR UPDATE""",(SITE,gid)).fetchone():
        raise HTTPException(409,"수신 중지 또는 등록 해제")
    row=snapshot(db,gid)
    if not row or row["stale"] or not row["health"]:
        raise HTTPException(409,"최근 장비 보고 없음")
    h=Health.model_validate(row["health"])
    if (str(h.boot),h.period,h.version)!=(item["boot"],item["previous"],item["version"]):
        raise HTTPException(409,"배포 대기 중 장비 상태 변경")
    update=run["action"]=="update"
    target=run["target"]
    if target==(h.version if update else str(h.period)):
        item.update(status="skipped",message="이미 적용됨")
        return
    task=Task(action=run["action"],period=h.period if update else int(target),boot=h.boot,
              previous=h.period,target=target if update else None,reason=run["reason"])
    job=enqueue(db,gid,task,run["actor"])
    item.update(status="pending",job=str(job["id"]))


def advance():
    with connect() as db:
        if not db.execute("SELECT 1 FROM fleet_runs WHERE site_id=%s AND state=ANY(%s)",(SITE,list(ACTIVE))).fetchone():
            return
        lock(db)
        run=db.execute("SELECT * FROM fleet_runs WHERE site_id=%s AND state=ANY(%s) FOR UPDATE",
                       (SITE,list(ACTIVE))).fetchone()
        if not run:
            return
        state=run["state"]
        items=run["items"]
        if state=="paused" and not any(i["status"]=="pending" for i in items):
            return
        blocked=False
        for item in items:
            if item["status"]=="pending":
                job=db.execute("""SELECT status,expires<=clock_timestamp() AS expired FROM agent_jobs
                    WHERE site_id=%s AND id=%s FOR UPDATE""",(SITE,item["job"])).fetchone()
                if job and job["status"]=="pending" and not job["expired"]:
                    return
                if job and job["status"]=="applied":
                    item.update(status="applied")
                else:
                    blocked=True
                    item.update(status="failed",message="확인 시간 초과 · 실제 상태 확인 필요" if job and job["expired"] else "장비 작업 실패 또는 취소")
        waiting=[i for i in items if i["status"]=="queued"]
        if state=="stopping":
            for item in waiting:
                item.update(status="cancelled")
            state="stopped"
        elif not waiting:
            state="finished"
        elif blocked and run["action"]=="update":
            state="paused"
        elif state=="running":
            try:
                dispatch(db,run,waiting[0])
            except HTTPException as e:
                waiting[0].update(status="failed",message=e.detail)
                if run["action"]=="update" and len(waiting)>1:
                    state="paused"
        if state=="running" and all(i["status"] not in ("queued","pending") for i in items):
            state="finished"
        db.execute("UPDATE fleet_runs SET items=%s,state=%s WHERE id=%s",(Jsonb(items),state,run["id"]))


async def worker():
    while True:
        try:
            await asyncio.to_thread(advance)
        except Exception:
            logging.exception("Fleet dispatch failed")
        await asyncio.sleep(3)

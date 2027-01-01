"""Administrator-only agent operations, delivered by authenticated status exchange."""
from typing import Annotated, Literal
from uuid import UUID
from fastapi import Depends, HTTPException, Response
from pydantic import Field, StrictBool
from contracts import Strict
from server.ingest import connect
from server.registry import admin, log, manage
from transport import GATEWAY, SITE


class Health(Strict):
    links: dict[Annotated[str,Field(pattern=r"^[a-z][a-z0-9_-]{0,31}$")],Literal["modbus","bacnet","rtu"]] | None = Field(default=None,max_length=64)
    typed_modbus: StrictBool = False
    rtu: StrictBool = False
    integrated: bool = False
    inputs: int = Field(default=0,ge=0)
    errors: int = Field(default=0,ge=0)
    ota: bool = False
    update_error: str = Field(default="",max_length=100)
    version: str | None = Field(default=None, pattern=r"^[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}$")
    system: str | None = Field(default=None, max_length=32)
    release: str | None = Field(default=None, max_length=96)
    arch: str | None = Field(default=None, max_length=32)
    boot: UUID
    applied: UUID | None
    period: Literal[10,30,60]
    can_restart: StrictBool
    cpu: float | None = Field(ge=0,le=100)
    memory: float | None = Field(ge=0,le=100)
    free: int = Field(ge=0)
    total: int = Field(gt=0)
    uptime: int = Field(ge=0)
    events: list[tuple[int,Literal["started","configured","offline","online","settings_error"]]] = Field(max_length=12)


class Task(Strict):
    action: Literal["configure","restart","update"]
    target: str | None = Field(default=None,pattern=r"^[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}$")
    period: Literal[10,30,60]
    boot: UUID
    previous: Literal[10,30,60]
    reason: str = Field(min_length=1,max_length=120)


def exchange(db,gid,health):
    if health.applied:
        db.execute("""UPDATE agent_jobs SET status='applied',finished=clock_timestamp()
            WHERE site_id=%s AND gateway_id=%s AND id=%s AND status='pending' AND period=%s
            AND (action='configure' OR boot<>%s) AND (action!='update' OR target=%s)""",
                   (SITE,gid,health.applied,health.period,health.boot,health.version))
    row=db.execute("""SELECT id,action,boot,period,target,extract(epoch FROM expires)::float8 AS expires
        FROM agent_jobs WHERE site_id=%s AND gateway_id=%s AND status='pending'
        AND boot=%s AND expires>clock_timestamp() ORDER BY created DESC LIMIT 1""",
        (SITE,gid,health.boot)).fetchone()
    if row and (row["action"]!="restart" or health.can_restart):
        return dict(row,id=str(row["id"]),boot=str(row["boot"]))


def snapshot(db,gid):
    table="gateway_status" if gid==GATEWAY else "push_queue_status"
    return db.execute(f"""SELECT body->'remote' AS health,received_at,
        clock_timestamp()-received_at>interval '125 seconds' AS stale FROM {table}
        WHERE site_id=%s AND gateway_id=%s ORDER BY received_at DESC LIMIT 1""",(SITE,gid)).fetchone()


@manage.get("/gateways/{gid}/remote")
def detail(gid:str,response:Response):
    response.headers["Cache-Control"]="no-store"
    with connect() as db:
        row=snapshot(db,gid)
        jobs=db.execute("""SELECT id,actor,reason,created,finished,action,previous,period,target,
            CASE WHEN status='pending' AND expires<=clock_timestamp() THEN 'expired' ELSE status END AS status
            FROM agent_jobs WHERE site_id=%s AND gateway_id=%s ORDER BY created DESC LIMIT 20""",(SITE,gid)).fetchall()
        from server.releases import available
        target=available(Health.model_validate(row["health"])) if row and row["health"] and gid!=GATEWAY else None
        return dict(report=row,jobs=jobs,target=target)


@manage.post("/gateways/{gid}/remote")
def issue(gid:str,item:Task,actor=Depends(admin)):
    with connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(417027)")
        if gid!=GATEWAY and not db.execute("""SELECT 1 FROM push_gateways WHERE site_id=%s
                AND gateway_id=%s AND enabled FOR UPDATE""",(SITE,gid)).fetchone():
            raise HTTPException(409,"사용 중인 게이트웨이를 확인하세요")
        row=snapshot(db,gid)
        if not row or row["stale"] or not row["health"]:
            raise HTTPException(409,"최근 장비 보고가 필요합니다")
        health=Health.model_validate(row["health"])
        if health.boot!=item.boot or health.period!=item.previous:
            raise HTTPException(409,"장비 상태가 변경되었습니다. 다시 조회하세요.")
        if item.action=="update":
            from server.releases import available
            if (gid==GATEWAY or not health.ota or not health.integrated or not item.target
                    or item.period!=health.period or item.target!=available(health)):
                raise HTTPException(409,"서명된 새 버전 및 현장 업데이트 허용 여부를 확인하세요")
        if item.action=="restart" and (not health.can_restart or item.period!=health.period):
            raise HTTPException(403,"현장 재시작 허용 설정을 확인하세요")
        if db.execute("""SELECT 1 FROM agent_jobs WHERE site_id=%s AND gateway_id=%s
                AND status='pending' AND expires>clock_timestamp()""",(SITE,gid)).fetchone():
            raise HTTPException(409,"처리 중인 요청이 있습니다")
        result=db.execute("""INSERT INTO agent_jobs(site_id,gateway_id,action,period,previous,boot,actor,reason,target)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id,expires""",
            (SITE,gid,item.action,item.period,health.period,health.boot,actor,item.reason,item.target)).fetchone()
        log(db,"gateway:"+gid,actor,"원격 관리 요청",dict(id=str(result["id"]),**item.model_dump(mode="json")))
        return result

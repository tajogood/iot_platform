"""Administrator-only agent operations, delivered by authenticated status exchange."""
from typing import Annotated, Literal
from uuid import UUID
from fastapi import Depends, HTTPException, Response
from pydantic import Field, StrictBool, model_validator
from gateway.link_settings import valid
from psycopg.types.json import Jsonb
from gateway.registers import decode
from contracts import Strict
from server.ingest import connect
from server.registry import admin, log, manage
from transport import GATEWAY, SITE


class ProbeResult(Strict):
    id: UUID
    code: Literal["ok","config","timeout","connection","rejected","short","changed","io"]
    elapsed_ms: int = Field(ge=0,le=150000)
    words: list[Annotated[int,Field(strict=True,ge=0,le=65535)]] = Field(max_length=2)
    exception: int | None = Field(default=None,ge=1,le=255)


LinkID=Annotated[str,Field(pattern=r"^([a-z][a-z0-9_-]{0,31})?$")]
Revision=Annotated[str,Field(pattern=r"^[a-f0-9]{24}$")]
Setting=Annotated[str,Field(min_length=1,max_length=21)]


class Link(Strict):
    driver: Literal["rtu","modbus"]
    current: Setting
    allowed: list[Setting] = Field(max_length=16)

    @model_validator(mode="after")
    def validate_settings(self):
        data=self.model_dump()
        if ((self.driver=="rtu" and self.allowed)
                or not all(valid(data,v) for v in [self.current,*self.allowed])):
            raise ValueError("Invalid line settings")
        return self


class Catalog(Strict):
    revision: Revision
    rows: dict[LinkID,Link] = Field(max_length=65)


class Change(Strict):
    link: LinkID
    revision: Revision
    after: Setting


class LinkResult(Strict):
    id: UUID
    code: Literal["ok","read","save","changed"]


class Recovery(Strict):
    managed: StrictBool
    restarts: int = Field(ge=0,le=5)
    last_exit: Literal["","collector","sender","exit"]
    waiting: int = Field(ge=0)
    isolated: int = Field(ge=0)
    restored: int = Field(ge=0)
    reconnections: int = Field(ge=0)
    verified: int | None = Field(default=None,ge=0)
    discarded: int | None = Field(default=None,ge=0)
    retry_count: int | None = Field(default=None,ge=0)


class UaTag(Strict):
    key: str = Field(pattern=r"^[0-9a-f]{64}$")
    path: str = Field(max_length=120)
    kind: Literal["Boolean","SByte","Byte","Int16","UInt16","Int32","UInt32","Int64","UInt64","Float","Double"]


class UaCatalog(Strict):
    state: Literal["off","loading","ready","dependency","error"]
    tags: list[UaTag] = Field(max_length=100)
    limited: bool = False


class Health(Strict):
    watches: int | None = Field(default=None,ge=0,le=64)
    fast_count: int = Field(default=0,ge=0,le=64)
    ua: UaCatalog | None = None
    ha_peer: str = Field(default="",pattern=r"^([a-z][a-z0-9_-]{1,47})?$")
    ha_tcp: list[LinkID] = Field(default_factory=list,max_length=65)
    recovery: Recovery | None = None
    catalog: Catalog | None = None
    link_result: LinkResult | None = None
    can_probe: StrictBool = False
    probe_result: ProbeResult | None = None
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
    action: Literal["configure","restart","update","probe","link"]
    change: Change | None = None
    point_id: str | None = Field(default=None,min_length=1,max_length=150)
    revision: int | None = Field(default=None,ge=1)
    target: str | None = Field(default=None,pattern=r"^[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}$")
    period: Literal[10,30,60]
    boot: UUID
    previous: Literal[10,30,60]
    reason: str = Field(min_length=1,max_length=120)


def candidates(db,gid,pid=None):
    return db.execute("""SELECT point_id,name,revision,spec->'edge' AS edge,spec->>'unit' AS unit
        FROM points WHERE site_id=%s AND source='push' AND spec->>'gateway_id'=%s
        AND state IN ('testing','operating') AND spec->'edge'->>'driver' IN ('modbus','rtu')
        AND (%s::text IS NULL OR point_id=%s) ORDER BY name""",(SITE,gid,pid,pid)).fetchall()


def probe_exchange(db,gid,health):
    job=db.execute("""SELECT id,boot,period,diagnostic,extract(epoch FROM expires)::float8 AS expires
        FROM agent_jobs WHERE site_id=%s AND gateway_id=%s AND action='probe'
        AND status='pending' AND expires>clock_timestamp() FOR UPDATE""",(SITE,gid)).fetchone()
    if not job:
        return
    snap=job["diagnostic"]
    if (job["boot"]!=health.boot or not health.can_probe or not health.integrated
            or candidates(db,gid,snap["point_id"])!=[snap]):
        db.execute("UPDATE agent_jobs SET status='cancelled',finished=clock_timestamp() WHERE id=%s",(job["id"],))
        return
    result=health.probe_result
    if not result or result.id!=job["id"]:
        return dict(action="probe",id=str(job["id"]),boot=str(job["boot"]),expires=job["expires"],
                    point_id=snap["point_id"],edge=snap["edge"])
    spec=snap["edge"]
    report=result.model_dump(mode="json")
    if result.code=="ok":
        try:
            raw=decode(result.words,spec.get("data_type","uint16"),spec.get("byte_order","big"))
            report.update(raw=raw,value=raw*spec["multiplier"])
        except ValueError:
            report["code"]="decode"
    status="applied" if report["code"]=="ok" else "failed"
    db.execute("""UPDATE agent_jobs SET status=%s,finished=clock_timestamp(),diagnostic=%s
        WHERE id=%s AND status='pending' AND expires>clock_timestamp()""",
        (status,Jsonb(dict(snap,result=report)),job["id"]))


def affected(db,gid,key,driver):
    return {r["point_id"]:r["edge"] for r in candidates(db,gid)
            if r["edge"]["driver"]==driver and r["edge"].get("link","")==key}


def link_exchange(db,gid,health):
    job=db.execute("""SELECT id,boot,diagnostic,extract(epoch FROM expires)::float8 AS expires
        FROM agent_jobs WHERE site_id=%s AND gateway_id=%s AND action='link'
        AND status='pending' AND expires>clock_timestamp() FOR UPDATE""",(SITE,gid)).fetchone()
    if not job:
        return
    snap=job["diagnostic"]
    data=health.catalog
    row=data.rows.get(snap["link"]) if data and health.integrated and health.boot==job["boot"] else None
    result=health.link_result
    status="cancelled"
    if row and row.driver==snap["driver"]:
        if result and result.id==job["id"]:
            snap["code"]=result.code
            if result.code!="ok":
                status="failed"
            elif data.revision!=snap["revision"] and row.current==snap["after"]:
                status="applied"
                snap["applied_revision"]=data.revision
        elif (data.revision==snap["revision"] and row.current==snap["before"]
              and valid(row.model_dump(),snap["after"])
              and affected(db,gid,snap["link"],row.driver)==snap["specs"]):
            return dict(action="link",id=str(job["id"]),boot=str(job["boot"]),expires=job["expires"],**snap)
    db.execute("""UPDATE agent_jobs SET status=%s,finished=clock_timestamp(),diagnostic=%s
        WHERE id=%s AND status='pending'""",(status,Jsonb(snap),job["id"]))


def exchange(db,gid,health):
    if gid!=GATEWAY:
        task=link_exchange(db,gid,health) or probe_exchange(db,gid,health)
        if task:
            return task
    if health.applied:
        db.execute("""UPDATE agent_jobs SET status='applied',finished=clock_timestamp()
            WHERE site_id=%s AND gateway_id=%s AND id=%s AND status='pending' AND period=%s
            AND action NOT IN ('probe','link') AND (action='configure' OR boot<>%s) AND (action!='update' OR target=%s)""",
                   (SITE,gid,health.applied,health.period,health.boot,health.version))
    row=db.execute("""SELECT id,action,boot,period,target,extract(epoch FROM expires)::float8 AS expires
        FROM agent_jobs WHERE site_id=%s AND gateway_id=%s AND status='pending'
        AND action NOT IN ('probe','link') AND boot=%s AND expires>clock_timestamp() ORDER BY created DESC LIMIT 1""",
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
        jobs=db.execute("""SELECT id,actor,reason,created,finished,expires,action,previous,period,target,diagnostic,
            CASE WHEN status='pending' AND expires<=clock_timestamp() THEN 'expired' ELSE status END AS status
            FROM agent_jobs WHERE site_id=%s AND gateway_id=%s ORDER BY created DESC LIMIT 20""",(SITE,gid)).fetchall()
        from server.releases import available
        target=available(Health.model_validate(row["health"])) if row and row["health"] and gid!=GATEWAY else None
        sensors=candidates(db,gid) if row and (row["health"] or {}).get("can_probe") and gid!=GATEWAY else []
        paired=bool(db.execute("SELECT 1 FROM gateway_pairs WHERE site_id=%s AND %s IN (main_id,spare_id)",
                               (SITE,gid)).fetchone())
        return dict(report=row,jobs=jobs,target=target,sensors=sensors,paired=paired)


@manage.post("/gateways/{gid}/remote")
def issue(gid:str,item:Task,actor=Depends(admin)):
    with connect() as db:
        return enqueue(db,gid,item,actor)


def enqueue(db,gid,item,actor):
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
    diagnostic=None
    if item.action in ("probe","link") and db.execute(
            "SELECT 1 FROM gateway_pairs WHERE site_id=%s AND %s IN (main_id,spare_id)",(SITE,gid)).fetchone():
        raise HTTPException(409,"이중화 중에는 개별 통신 진단과 연결 변경이 제한됩니다")
    if item.action=="link":
        change=item.change
        line=health.catalog.rows.get(change.link) if change and health.catalog else None
        if (gid==GATEWAY or not line or not health.integrated or not item.reason.strip()
                or item.target is not None or item.period!=health.period or item.point_id is not None
                or item.revision is not None or health.catalog.revision!=change.revision
                or line.current==change.after or not valid(line.model_dump(),change.after)
                or (line.driver=="rtu" and not health.rtu)):
            raise HTTPException(409,"현장 허용 목록과 최신 설정을 확인하세요")
        specs=affected(db,gid,change.link,line.driver)
        if not specs:
            raise HTTPException(409,"연결된 시험·운영 센서가 필요합니다")
        diagnostic=Jsonb(dict(**change.model_dump(),before=line.current,driver=line.driver,specs=specs))
    elif item.change is not None:
        raise HTTPException(422,"통신 설정 작업만 변경값을 지정할 수 있습니다")
    elif item.action=="probe":
        if (gid==GATEWAY or not health.integrated or not health.can_probe or not item.point_id
                or item.period!=health.period or item.target is not None):
            raise HTTPException(409,"통합 에이전트 v1.8 이상과 진단 대상 센서를 확인하세요")
        rows=candidates(db,gid,item.point_id)
        if not rows or item.revision!=rows[0]["revision"]:
            raise HTTPException(409,"이 게이트웨이의 시험·운영 중인 Modbus 센서를 다시 선택하세요")
        diagnostic=Jsonb(rows[0])
    elif item.point_id is not None or item.revision is not None:
        raise HTTPException(422,"진단 작업에만 센서를 지정할 수 있습니다")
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
    result=db.execute("""INSERT INTO agent_jobs(site_id,gateway_id,action,period,previous,boot,actor,reason,target,diagnostic)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id,expires""",
        (SITE,gid,item.action,item.period,health.period,health.boot,actor,item.reason,item.target,diagnostic)).fetchone()
    log(db,"gateway:"+gid,actor,"원격 관리 요청",dict(id=str(result["id"]),**item.model_dump(mode="json")))
    return result

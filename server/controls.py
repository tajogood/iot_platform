"""Gateway-initiated, single delivery binary output commands."""
from typing import Literal
from uuid import UUID

from fastapi import Depends, Header, HTTPException, Response
from psycopg.types.json import Jsonb
from pydantic import Field, StrictBool

from contracts import Strict
from server.gateways import authenticate, inbound
from server.ingest import connect
from server.registry import admin, manage
from transport import SITE


class Output(Strict):
    channel: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,39}$")
    name: str = Field(min_length=1,max_length=80)
    kind: Literal["fan","lamp","pump","relay"]


class Poll(Strict):
    outputs: list[Output] = Field(max_length=64)


class Order(Output):
    command_id: UUID
    desired: StrictBool
    reason: str = Field(min_length=1,max_length=160)


class Result(Strict):
    actual: StrictBool | None
    note: str = Field(default="",max_length=160)


def reset_outputs(db,gid):
    from server.automation import pause
    pause(db,gid,"게이트웨이 변경 · 중지")
    db.execute("""UPDATE push_gateways SET outputs='[]',control_seen=NULL
                  WHERE site_id=%s AND gateway_id=%s""",(SITE,gid))
    db.execute("""UPDATE control_commands SET status='cancelled',finished_at=clock_timestamp()
        WHERE site_id=%s AND gateway_id=%s AND status='queued' AND expires_at>clock_timestamp()""",(SITE,gid))


def gateway(db,gid,lock=False):
    row=db.execute("""SELECT outputs,control_seen,enabled AND
        coalesce(control_seen>clock_timestamp()-interval '15 seconds',false) AS ready
        FROM push_gateways WHERE site_id=%s AND gateway_id=%s"""+(" FOR UPDATE" if lock else ""),
        (SITE,gid)).fetchone()
    if not row:
        raise HTTPException(404,"HTTP 게이트웨이를 확인하세요")
    return row


@manage.get("/gateways/{gid}/commands")
def history(gid:str,response:Response):
    response.headers["Cache-Control"]="no-store"
    with connect() as db:
        row=gateway(db,gid)
        rows=db.execute("""SELECT command_id,channel,label,kind,desired,actor,reason,created_at,
            expires_at,claimed_at,finished_at,actual,note,
            CASE WHEN status IN ('queued','sent') AND expires_at<=clock_timestamp()
                 THEN 'expired' ELSE status END AS status
            FROM control_commands WHERE site_id=%s AND gateway_id=%s ORDER BY created_at DESC LIMIT 100""",
            (SITE,gid)).fetchall()
        from server.automation import snapshot
        return dict(**row,history=rows,**snapshot(db,gid))


@manage.post("/gateways/{gid}/commands")
def issue(gid:str,item:Order,actor=Depends(admin)):
    with connect() as db:
        return enqueue(db,gid,item,actor)


def enqueue(db,gid,item,actor):
    row=gateway(db,gid,True)
    if not row["ready"] or item.model_dump(include={"channel","name","kind"}) not in row["outputs"]:
        raise HTTPException(409,"게이트웨이 제어 연결과 출력 목록을 확인하세요")
    active=db.execute("""SELECT 1 FROM control_commands WHERE site_id=%s AND gateway_id=%s
        AND channel=%s AND status IN ('queued','sent') AND expires_at>clock_timestamp()""",
        (SITE,gid,item.channel)).fetchone()
    if active:
        raise HTTPException(409,"이 채널에 처리 중인 명령이 있습니다")
    result=db.execute("""INSERT INTO control_commands
        (site_id,gateway_id,command_id,channel,label,kind,desired,actor,reason)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING command_id,expires_at""",
        (SITE,gid,item.command_id,item.channel,item.name,item.kind,item.desired,actor,item.reason)).fetchone()
    if not result:
        raise HTTPException(409,"이미 접수된 명령입니다. 이력을 확인하세요")
    from server.automation import pause
    pause(db,gid,"수동 명령 · 중지",item.channel)
    return result


@manage.post("/gateways/{gid}/commands/{cid}/cancel")
def cancel(gid:str,cid:UUID,actor=Depends(admin)):
    with connect() as db:
        gateway(db,gid,True)
        row=db.execute("""UPDATE control_commands SET status='cancelled',finished_at=clock_timestamp(),note=%s
            WHERE site_id=%s AND gateway_id=%s AND command_id=%s AND status='queued'
            AND expires_at>clock_timestamp() RETURNING status""",("취소 · "+actor,SITE,gid,cid)).fetchone()
        if not row:
            raise HTTPException(409,"전달 전 대기 중인 명령만 취소할 수 있습니다")
        return row


@inbound.post("/{gid}/commands/poll")
def poll(gid:str,item:Poll,response:Response,x_gateway_key:str=Header(default="")):
    response.headers["Cache-Control"]="no-store"
    outputs=[o.model_dump() for o in item.outputs]
    if len({o.channel for o in item.outputs})!=len(outputs):
        raise HTTPException(422,"출력 채널 ID가 중복됩니다")
    with connect() as db:
        authenticate(db,gid,x_gateway_key)  # locks the gateway until commit
        db.execute("""UPDATE push_gateways SET control_seen=clock_timestamp(),outputs=%s
            WHERE site_id=%s AND gateway_id=%s""",(Jsonb(outputs),SITE,gid))
        from server.automation import evaluate
        evaluate(db,gid,outputs)
        waiting=db.execute("""SELECT command_id,channel,label AS name,kind,desired,expires_at
            FROM control_commands WHERE site_id=%s AND gateway_id=%s AND status='queued'
            AND expires_at>clock_timestamp() ORDER BY created_at""",(SITE,gid)).fetchall()
        commands=[]
        for row in waiting:
            if {k:row[k] for k in ("channel","name","kind")} not in outputs:
                db.execute("""UPDATE control_commands SET status='cancelled',note='출력 변경',
                    finished_at=clock_timestamp() WHERE command_id=%s""",(row["command_id"],))
                continue
            if db.execute("""UPDATE control_commands SET status='sent',claimed_at=clock_timestamp()
                WHERE command_id=%s AND status='queued' AND expires_at>clock_timestamp()""",
                (row["command_id"],)).rowcount:
                commands.append(row)
        return {"commands":commands}


@inbound.post("/{gid}/commands/{cid}/result")
def result(gid:str,cid:UUID,item:Result,x_gateway_key:str=Header(default="")):
    with connect() as db:
        authenticate(db,gid,x_gateway_key)
        row=db.execute("""SELECT status,desired,actual,note FROM control_commands
            WHERE site_id=%s AND gateway_id=%s AND command_id=%s FOR UPDATE""",(SITE,gid,cid)).fetchone()
        if not row:
            raise HTTPException(404,"명령을 찾을 수 없습니다")
        if row["status"] in ("success","failed") and (row["actual"],row["note"])==(item.actual,item.note):
            return {"status":row["status"]}
        status="success" if item.actual==row["desired"] else "failed"
        if not db.execute("""UPDATE control_commands SET status=%s,actual=%s,note=%s,
            finished_at=clock_timestamp() WHERE command_id=%s AND status='sent' AND expires_at>clock_timestamp()""",
            (status,item.actual,item.note,cid)).rowcount:
            raise HTTPException(409,"이미 처리되었거나 유효하지 않은 명령입니다")
        return {"status":status}

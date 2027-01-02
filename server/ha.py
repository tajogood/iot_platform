"""Exclusive short-lived ownership for paired HTTP agents polling Modbus TCP."""
from typing import Literal
from uuid import UUID
from fastapi import Depends, HTTPException
from pydantic import Field
from contracts import Strict
from server.ingest import connect
from server.registry import manage, admin, log
from transport import SITE


class Pair(Strict):
    main_id: str
    spare_id: str
    op: Literal["create","switch","remove"]
    generation: UUID | None = None
    reason: str = Field(min_length=1,max_length=120)


def find(db,gid):
    return db.execute("""SELECT *,expires>clock_timestamp() AS live,
        expires+interval '20 seconds'>clock_timestamp() AS grace FROM gateway_pairs
        WHERE site_id=%s AND %s IN (main_id,spare_id) FOR UPDATE""",(SITE,gid)).fetchone()


def devices(db):
    return db.execute("""SELECT g.gateway_id AS gid,g.name,g.enabled,
        q.received_at>clock_timestamp()-interval '25 seconds' AS fresh,
        q.body->'remote'->>'ha_peer' AS peer,q.body->'remote'->'ha_tcp' AS tcp,
        q.body->'remote'->>'integrated'='true' AS integrated,
        q.body->>'pending' AS pending
        FROM push_gateways g LEFT JOIN push_queue_status q USING(site_id,gateway_id)
        WHERE g.site_id=%s ORDER BY g.gateway_id""",(SITE,)).fetchall()


def inputs(db,gid):
    return db.execute("""SELECT point_id,spec->'edge' AS edge,(spec->>'interval_s')::int AS seconds
        FROM points WHERE site_id=%s AND source='push' AND spec->>'gateway_id'=%s
        AND jsonb_typeof(spec->'edge')='object' AND state IN ('testing','operating')
        ORDER BY point_id""",(SITE,gid)).fetchall()


def compatible(plan,tcp):
    return all(r["edge"]["driver"]=="modbus" and r["edge"].get("link","") in (tcp or []) for r in plan)


@manage.get("/gateways/ha")
def status():
    with connect() as db:
        pairs=db.execute("""SELECT main_id,spare_id,holder,desired,generation,switched,switches,confirmed,
            greatest(0,ceil(extract(epoch FROM expires-clock_timestamp())))::int AS remaining
            FROM gateway_pairs WHERE site_id=%s ORDER BY main_id""",(SITE,)).fetchall()
        events=db.execute("""SELECT actor,happened_at,kind,detail FROM device_history
            WHERE site_id=%s AND (kind LIKE '이중화 %%' OR kind='수집 장비 전환')
            ORDER BY id DESC LIMIT 20""",(SITE,)).fetchall()
        return dict(devices=devices(db),pairs=pairs,events=events)


@manage.post("/gateways/ha")
def change(item:Pair,actor=Depends(admin)):
    main,spare=item.main_id,item.spare_id
    with connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(317001)")
        db.execute("SELECT pg_advisory_xact_lock(417027)")
        ids=[main,spare]
        db.execute("""SELECT gateway_id FROM push_gateways WHERE site_id=%s
            AND gateway_id=ANY(%s) ORDER BY gateway_id FOR UPDATE""",(SITE,ids)).fetchall()
        pair=find(db,main)
        members={d["gid"]:d for d in devices(db)}
        def ready(gid,peer):
            d=members.get(gid)
            return d and d["enabled"] and d["fresh"] and d["integrated"] and d["peer"]==peer
        if item.op=="create":
            if main==spare or pair or find(db,spare) or not ready(main,spare) or not ready(spare,main):
                raise HTTPException(409,"다른 이중화 그룹에 속하지 않고 서로를 지정한 두 장비의 최근 보고를 확인하세요")
            plan=inputs(db,main)
            if not plan or inputs(db,spare) or not all(compatible(plan,members[g]["tcp"]) for g in ids):
                raise HTTPException(409,"주 장비의 Modbus TCP 센서와 두 PC의 장비 ID를 확인하고 대기 장비의 기존 수집을 해제하세요")
            if any(members[g]["pending"]!="0" for g in ids) or db.execute("""SELECT 1 FROM agent_jobs
                WHERE site_id=%s AND gateway_id=ANY(%s) AND status='pending' AND expires>clock_timestamp()""",
                (SITE,ids)).fetchone():
                raise HTTPException(409,"전송 대기열과 원격 작업을 먼저 완료하세요")
            db.execute("INSERT INTO gateway_pairs(site_id,main_id,spare_id,holder) VALUES(%s,%s,%s,%s)",
                       (SITE,main,spare,main))
        else:
            if not pair or pair["spare_id"]!=spare or pair["generation"]!=item.generation:
                raise HTTPException(409,"이중화 상태가 바뀌었습니다. 다시 확인하세요")
            if item.op=="remove":
                if pair["holder"]!=main and pair["live"]:
                    raise HTTPException(409,"주 장비로 전환하거나 대기 장비의 수집 권한이 만료된 후 해제하세요")
                db.execute("DELETE FROM gateway_pairs WHERE site_id=%s AND main_id=%s",(SITE,main))
            else:
                target=spare if pair["holder"]==main else main
                if (pair["desired"] or not ready(target,pair["holder"])
                        or not compatible(inputs(db,main),members[target]["tcp"])):
                    raise HTTPException(409,"전환 대상의 보고, 장비 설정 및 진행 중인 전환을 확인하세요")
                db.execute("UPDATE gateway_pairs SET desired=%s WHERE site_id=%s AND main_id=%s",(target,SITE,main))
        log(db,"gateway:"+main,actor,"이중화 "+{"create":"등록","remove":"해제","switch":"전환 요청"}[item.op],item.model_dump(mode="json"))
        return {"ok":True}


def grant(db,gid,health):
    pair=find(db,gid)
    if not pair:
        return None
    main,spare=pair["main_id"],pair["spare_id"]
    owner=pair["holder"]
    plan=inputs(db,main)
    def idle(role):
        return dict(inputs=[],ha=dict(role=role,main=main))
    if (not health.integrated or health.ha_peer!=(spare if gid==main else main)
            or not compatible(plan,health.ha_tcp)):
        return idle("blocked")
    if pair["live"] and (gid!=owner or pair["holder_boot"] not in (None,health.boot)):
        return idle("standby")
    if pair["desired"] and gid!=pair["desired"] and pair["grace"]:
        return idle("draining")
    if pair["live"]:
        # A late renewal must not extend an already expired generation.
        row=db.execute("""UPDATE gateway_pairs SET confirmed=true,holder_boot=%s,expires=clock_timestamp()+interval '40 seconds'
            WHERE site_id=%s AND main_id=%s AND expires>clock_timestamp() RETURNING generation""",(health.boot,SITE,main)).fetchone()
        if not row:
            return idle("standby")
    else:
        row=db.execute("""UPDATE gateway_pairs SET confirmed=true,holder=%s,holder_boot=%s,generation=gen_random_uuid(),desired=NULL,
            expires=clock_timestamp()+interval '40 seconds', switches=switches+%s,
            switched=CASE WHEN holder<>%s THEN clock_timestamp() ELSE switched END
            WHERE site_id=%s AND main_id=%s RETURNING generation""",(gid,health.boot,int(owner!=gid),gid,SITE,main)).fetchone()
        if owner!=gid:
            log(db,"gateway:"+main,"system","수집 장비 전환",dict(previous=owner,current=gid,
                mode="manual" if pair["desired"]==gid else "automatic"))
    return dict(inputs=plan,ha=dict(role="active",main=main,generation=str(row["generation"])))


def source(db,gid,generation):
    pair=find(db,gid)
    if generation is not None:
        if not pair or not pair["live"] or pair["holder"]!=gid or pair["generation"]!=generation:
            raise HTTPException(409,"만료된 수집 권한 · 원본을 현장에 보류합니다")
        return pair["main_id"],True
    if pair and not pair["confirmed"] and pair["live"] and gid==pair["main_id"]:
        return gid,None  # Finish pre-pair traffic until the first lease is issued.
    return gid,False if pair else None

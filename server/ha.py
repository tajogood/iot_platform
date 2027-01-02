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


def requirements(db):
    # One aggregate for all device plans. No IPs or serial paths leave the agents.
    return {row["gid"]:row for row in db.execute("""SELECT spec->>'gateway_id' AS gid,
        count(*) AS sensors,
        bool_and(spec->'edge'->>'driver'='modbus') AS supported,
        array_agg(DISTINCT coalesce(spec->'edge'->>'link','')) AS links
        FROM points WHERE site_id=%s AND source='push'
        AND jsonb_typeof(spec->'edge')='object' AND state IN ('testing','operating')
        GROUP BY spec->>'gateway_id'""",(SITE,))}


def assess(members,plans,main,spare,target=None):
    plan=plans.get(main)
    issues=[]
    if not plan:
        issues.append("주 장비에 시험·운영 센서가 없습니다")
    elif not plan["supported"]:
        issues.append("주 장비에 Modbus TCP 이외의 자동 수집 센서가 있습니다")
    if spare in plans:
        issues.append("대기 장비의 별도 센서 배정을 해제하세요")
    for gid,peer in ((main,spare),(spare,main)):
        if target and gid!=target:
            continue
        d=members.get(gid)
        if not d or not d["enabled"]:
            issues.append(gid+" · 수신 중지 또는 미등록")
        elif not d["fresh"]:
            issues.append(gid+" · 최근 25초 내 상태 보고 없음")
        elif not d["integrated"] or d["peer"]!=peer:
            issues.append(gid+" · 현장 콘솔에서 상대 ID "+peer+" 지정 필요")
        else:
            missing=set((plan or {}).get("links",[]))-set(d["tcp"] or [])
            if missing:
                issues.append(gid+" · TCP 장비 설정 누락 또는 수집 지연 · "+", ".join(k or "기본 장비" for k in sorted(missing)))
            if not target and d["pending"]!="0":
                issues.append(gid+" · 전송 대기열 확인 필요")
    return dict(sensors=plan["sensors"] if plan else 0,issues=issues)


def snapshot(db,watch=False):
    pairs=db.execute("""SELECT main_id,spare_id,holder,desired,generation,switched,switches,confirmed,
        first_good_at,first_good_point,
        greatest(0,ceil(extract(epoch FROM expires-clock_timestamp())))::int AS remaining
        FROM gateway_pairs WHERE site_id=%s ORDER BY main_id""",(SITE,)).fetchall()
    if watch and not pairs:
        return [],[]
    members={d["gid"]:d for d in devices(db)}
    plans=requirements(db)
    for p in pairs:
        main,spare=p["main_id"],p["spare_id"]
        target=spare if main==p["holder"] else main
        p["check"]=assess(members,plans,main,spare,target)
        p["check"]["target"]=target
    if watch:
        return pairs,[]
    for d in members.values():
        if d["peer"] in members:
            d["check"]=assess(members,plans,d["gid"],d["peer"])
    return pairs,list(members.values())


def confirm_sample(db,logical,batch):
    # A replay or a timestamp collision must not certify a different message.
    for r in batch.readings:
        if r.quality!="good":
            continue
        if db.execute("""UPDATE gateway_pairs SET first_good_at=clock_timestamp(),first_good_point=%s
            WHERE site_id=%s AND main_id=%s AND generation=%s AND first_good_at IS NULL
            AND EXISTS (SELECT 1 FROM readings WHERE site_id=%s AND point_id=%s
                AND ts=%s AND message_id=%s AND quality='good') RETURNING main_id""",
            (r.point_id,SITE,logical,batch.generation,SITE,r.point_id,r.ts,batch.message_id)).fetchone():
            return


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
        pairs,rows=snapshot(db)
        events=db.execute("""SELECT actor,happened_at,kind,detail FROM device_history
            WHERE site_id=%s AND (kind LIKE '이중화 %%' OR kind='수집 장비 전환')
            ORDER BY id DESC LIMIT 20""",(SITE,)).fetchall()
        return dict(devices=rows,pairs=pairs,events=events)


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
        if item.op=="create":
            if main==spare or pair or find(db,spare):
                raise HTTPException(409,"서로 다른 미배정 게이트웨이를 선택하세요")
            check=assess(members,requirements(db),main,spare)
            if check["issues"]:
                raise HTTPException(409," / ".join(check["issues"]))
            if db.execute("""SELECT 1 FROM agent_jobs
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
                if pair["desired"]:
                    raise HTTPException(409,"이미 전환 중입니다")
                check=assess(members,requirements(db),main,spare,target)
                if check["issues"]:
                    raise HTTPException(409," / ".join(check["issues"]))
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
            first_good_at=NULL,first_good_point=NULL,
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
        return pair["main_id"],True,pair["first_good_at"] is None
    if pair and not pair["confirmed"] and pair["live"] and gid==pair["main_id"]:
        return gid,None,False  # Finish pre-pair traffic until the first lease is issued.
    return gid,False if pair else None,False

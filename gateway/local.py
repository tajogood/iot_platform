"""Local status, limited event history and a short-lived collection plan."""
import hashlib
import json
import time

from gateway.remote import VERSION
from gateway.registers import extended


def schema(db):
    db.execute("CREATE TABLE IF NOT EXISTS local_meta(name TEXT PRIMARY KEY, data TEXT NOT NULL)")
    db.execute("""CREATE TABLE IF NOT EXISTS local_last(
        point TEXT PRIMARY KEY,ts TEXT,value REAL,quality TEXT)""")
    db.execute("CREATE TABLE IF NOT EXISTS local_events(at REAL,kind TEXT,detail TEXT)")


def get(db,name,default=None):
    row=db.execute("SELECT data FROM local_meta WHERE name=?",(name,)).fetchone()
    return json.loads(row[0]) if row else default


def put(db,name,data):
    db.execute("INSERT OR REPLACE INTO local_meta VALUES(?,?)",(name,json.dumps(data)))


def log(db,kind,detail):
    db.execute("INSERT INTO local_events VALUES(?,?,?)",(time.time(),kind,detail))
    db.execute("DELETE FROM local_events WHERE rowid <= last_insert_rowid()-300")


def sample(db,row):
    pid=row.get("point_id")
    if not pid or not row.get("ts"):
        return
    last=db.execute("SELECT quality FROM local_last WHERE point=?",(pid,)).fetchone()
    quality=row.get("quality","good")
    if not last or quality!=last[0]:
        log(db,"sensor",pid+" · "+quality)
    db.execute("INSERT OR REPLACE INTO local_last VALUES(?,?,?,?)",
               (pid,row["ts"],row.get("value"),quality))


def identity(cfg):
    return hashlib.sha256(json.dumps([cfg.get(k) for k in ("base","gid","key")]).encode()).hexdigest()


def cached_plan(db):
    return get(db,"typed_plan") or get(db,"linked_plan") or get(db,"plan",{})


def restore(db,edge):
    if get(db,"version")!=VERSION:
        put(db,"typed_plan",{})
    plan=cached_plan(db)
    left=plan.get("at",0)+86400-time.time()
    with db:
        if not edge.config.get("ha_peer") and not plan.get("ha") and 0<left<=86400 and plan.get("owner")==identity(edge.config):
            edge.plan=plan["rows"]
            edge.deadline=time.monotonic()+left
        else:
            put(db,"plan",{})
            put(db,"linked_plan",{})
            put(db,"typed_plan",{})
        log(db,"service","수집기 시작 · v"+VERSION+" · 복구 센서 "+str(len(edge.plan))+"개")
        put(db,"version",VERSION)
        put(db,"heartbeat",{})
        if edge.restarts:
            reason={"collector":"수집 정지","sender":"전송 정지"}.get(edge.last_exit,"프로세스 종료")
            log(db,"service",reason+" 후 재시작 · 연속 "+str(edge.restarts)+"회")


def heartbeat(db,edge,code):
    now=time.time()
    with db:
        old=get(db,"heartbeat",{})
        if old.get("code")!=code:
            log(db,"link","중앙 서버 연결" if code==200 else "연결 실패 · "+str(code or "네트워크"))
        if code==200:
            old_plan=cached_plan(db)
            if old_plan.get("rows")!=edge.plan:
                log(db,"plan","설정 동기화 · 센서 "+str(len(edge.plan))+"개")
            # On rollback, older readers must never poll a named device on the default address.
            named=any(row["edge"].get("link") for row in edge.plan)
            typed=any(row["edge"]["driver"]=="opcua" or extended(row["edge"]) for row in edge.plan)
            key="typed_plan" if typed else "linked_plan" if named else "plan"
            for name in ("plan","linked_plan","typed_plan"):
                if name!=key:
                    put(db,name,{})
            paired=bool(edge.ha_role or edge.config.get("ha_peer"))
            put(db,key,dict(at=0 if paired else min(now,now+edge.deadline-time.monotonic()-86400),owner=identity(edge.config),rows=edge.plan,ha=paired))
            if old.get("role","")!=edge.ha_role:
                log(db,"service","이중화 역할 · "+(edge.ha_role or "해제"))
        elif code in (401,403):
            put(db,"plan",{})
            put(db,"linked_plan",{})
            put(db,"typed_plan",{})
        put(db,"heartbeat",dict(at=now,code=code,role=edge.ha_role))


def worker(db,edge):
    with db:
        evaluate_watches(db,edge)
        recovery=edge.recovery()
        previous=get(db,"worker",{}).get("recovery",{})
        if previous.get("isolated",0)!=recovery["isolated"]:
            log(db,"sensor","Modbus 재시도 제한 · "+str(recovery["isolated"])+"대")
        put(db,"worker",dict(at=time.time(),recovery=recovery,
                             ua=dict(state=edge.ua.report["state"],count=len(edge.ua.report["tags"])),errors=sorted(edge.errors),polling=edge.poller.stats(),
                             revision=edge.config.get("local_revision","")))


def eligible(row):
    return (row.get("operating") and row.get("revision") and row["seconds"]>5
            and row["edge"]["driver"] in ("modbus","rtu","bacnet","opcua"))


def configure_watch(db,cfg,body):
    import math
    pid=body["point"]
    with db:
        db.execute("BEGIN IMMEDIATE")
        rules=get(db,"watches",{})
        if body.get("remove"):
            rules.pop(pid,None)
        else:
            plan=cached_plan(db)
            row=next((r for r in plan.get("rows",[]) if r["point_id"]==pid),None)
            low,high,seconds=float(body["low"]),float(body["high"]),body["seconds"]
            if (not row or not eligible(row) or cfg.get("ha_peer") or plan.get("ha")
                or not 0<=time.time()-plan.get("at",0)<86400
                or plan.get("owner")!=identity(cfg) or body["revision"]!=row["revision"]
                or body["local"]!=cfg.get("local_revision","")
                or not math.isfinite(low) or not math.isfinite(high) or low>=high
                or type(seconds)!=int or not 5<=seconds<row["seconds"] or len(rules)>=64 and pid not in rules):
                raise ValueError()
            rules[pid]=dict(low=low,high=high,seconds=seconds,revision=row["revision"],
                            local=body["local"],owner=identity(cfg),created=time.time())
        put(db,"watches",rules)
        log(db,"watch",pid+(" · 규칙 삭제" if body.get("remove") else " · 규칙 저장"))


def evaluate_watches(db,edge):
    from datetime import datetime
    rules=get(db,"watches",{})
    now,mono=time.time(),time.monotonic()
    rows={r["point_id"]:r for r in edge.plan} if rules else {}
    fast={}
    states={}
    for pid,rule in rules.items():
        row=rows.get(pid)
        if (not row or not eligible(row) or row["revision"]!=rule["revision"]
                or rule["owner"]!=identity(edge.config) or rule["local"]!=edge.config.get("local_revision","")
                or edge.ha_role or edge.config.get("ha_peer") or mono>=edge.deadline):
            states[pid]="blocked"
            continue
        if not edge.offline_since:
            states[pid]="standby"
            continue
        sample=db.execute("SELECT ts,value,quality FROM local_last WHERE point=?",(pid,)).fetchone()
        states[pid]="waiting"
        if not sample or sample[2]!="good" or sample[1] is None:
            continue
        try:
            ts=datetime.fromisoformat(sample[0].replace("Z","+00:00")).timestamp()
        except (ValueError,TypeError,OverflowError,OSError):
            continue
        active=edge.fast.get(pid)==(rule["seconds"],rule["created"])
        period=rule["seconds"]
        if ts<max(edge.offline_since,rule["created"]) or not 0<=now-ts<=max(15,period*2):
            continue
        if sample[1]>=rule["high"] or (active and sample[1]>rule["low"]):
            fast[pid]=(rule["seconds"],rule["created"])
            states[pid]="active"
            if not active:
                edge.due[pid]=min(edge.due.get(pid,mono),mono+max(0,period-(now-ts)))
        else:
            states[pid]="normal"
    for pid in edge.fast.keys() ^ fast.keys():
        log(db,"watch",pid+(" · 고속 수집 시작" if pid in fast else " · 고속 수집 해제"))
    edge.fast=fast
    edge.watch_count=len(rules)
    put(db,"watch_states",states)

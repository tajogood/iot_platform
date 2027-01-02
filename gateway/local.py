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
            put(db,key,dict(at=0 if paired else now,owner=identity(edge.config),rows=edge.plan,ha=paired))
            if old.get("role","")!=edge.ha_role:
                log(db,"service","이중화 역할 · "+(edge.ha_role or "해제"))
        elif code in (401,403):
            put(db,"plan",{})
            put(db,"linked_plan",{})
            put(db,"typed_plan",{})
        put(db,"heartbeat",dict(at=now,code=code,role=edge.ha_role))


def worker(db,edge):
    with db:
        recovery=edge.recovery()
        previous=get(db,"worker",{}).get("recovery",{})
        if previous.get("isolated",0)!=recovery["isolated"]:
            log(db,"sensor","Modbus 재시도 제한 · "+str(recovery["isolated"])+"대")
        put(db,"worker",dict(at=time.time(),recovery=recovery,
                             ua=dict(state=edge.ua.report["state"],count=len(edge.ua.report["tags"])),errors=sorted(edge.errors),polling=edge.poller.stats(),
                             revision=edge.config.get("local_revision","")))

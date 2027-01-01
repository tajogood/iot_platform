"""Local status, limited event history and a short-lived collection plan."""
import hashlib
import json
import time

from gateway.remote import VERSION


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


def restore(db,edge):
    plan=get(db,"linked_plan") or get(db,"plan",{})
    left=plan.get("at",0)+86400-time.time()
    with db:
        if 0<left<=86400 and plan.get("owner")==identity(edge.config):
            edge.plan=plan["rows"]
            edge.deadline=time.monotonic()+left
        else:
            put(db,"plan",{})
            put(db,"linked_plan",{})
        log(db,"service","수집기 시작 · v"+VERSION+" · 복구 센서 "+str(len(edge.plan))+"개")
        put(db,"version",VERSION)
        put(db,"heartbeat",{})


def heartbeat(db,edge,code):
    now=time.time()
    with db:
        old=get(db,"heartbeat",{})
        if old.get("code")!=code:
            log(db,"link","중앙 서버 연결" if code==200 else "연결 실패 · "+str(code or "네트워크"))
        if code==200:
            old_plan=get(db,"linked_plan") or get(db,"plan",{})
            if old_plan.get("rows")!=edge.plan:
                log(db,"plan","설정 동기화 · 센서 "+str(len(edge.plan))+"개")
            # On rollback, older readers must never poll a named device on the default address.
            named=any(row["edge"].get("link") for row in edge.plan)
            put(db,"plan" if named else "linked_plan",{})
            put(db,"linked_plan" if named else "plan",dict(at=now,owner=identity(edge.config),rows=edge.plan))
        elif code in (401,403):
            put(db,"plan",{})
            put(db,"linked_plan",{})
        put(db,"heartbeat",dict(at=now,code=code))


def worker(db,edge):
    with db:
        put(db,"worker",dict(at=time.time(),errors=sorted(edge.errors),
                             revision=edge.config.get("local_revision","")))

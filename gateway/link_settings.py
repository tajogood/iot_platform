"""Only locally approved endpoints and serial framing may cross the control channel."""
import asyncio
import ipaddress
import json
import math
import secrets
import time

from gateway import local, polling, registers
from gateway.upgrade import write

BAUD=(1200,2400,4800,9600,19200,38400,57600,115200)


def endpoint(value):
    host,sep,port=value.partition(":")
    ip=ipaddress.IPv4Address(host)
    if (not sep or ip.is_unspecified or ip.is_multicast or int(ip)==4294967295
            or not port.isascii() or not port.isdecimal() or not 1<=int(port)<=65535):
        raise ValueError("Invalid endpoint")
    return f"{ip}:{int(port)}"


def policy(cfg,text):
    if not isinstance(text,str) or len(text)>65536:
        raise ValueError()
    targets={}
    for line in text.splitlines():
        if not line.strip():
            continue
        key,sep,value=line.strip().partition("=")
        key=key.strip()
        if not sep or (not cfg.get("modbus") if not key else
                       cfg["links"].get(key,{}).get("driver")!="modbus"):
            raise ValueError()
        values=targets.setdefault(key,[])
        address=endpoint(value.strip())
        if address not in values:
            values.append(address)
        if len(values)>16:
            raise ValueError()
    return targets


def catalog(cfg):
    if not cfg.get("allow_link_changes"):
        return None
    rows={}
    for key,values in cfg.get("approved_tcp",{}).items():
        item=cfg["links"][key] if key else dict(host=cfg["modbus"],port=cfg.get("modbus_port",502))
        current=endpoint(f"{item['host']}:{item['port']}")
        if current in values:
            rows[key]=dict(driver="modbus",current=current,allowed=values)
    for key,item in cfg.get("links",{}).items():
        if item["driver"]=="rtu":
            rows[key]=dict(driver="rtu",current=f"{item['baud']}/{item['parity']}/{item['stop']}",allowed=[])
    return dict(revision=cfg["local_revision"],rows=rows)


def valid(row,value):
    if row["driver"]=="modbus":
        return value in row["allowed"] and endpoint(value)==value
    return value in {f"{b}/{p}/{s}" for b in BAUD for p in "NEO" for s in (1,2)}


def proposal(cfg,job):
    data=catalog(cfg)
    key,value=job["link"],job["after"]
    row=data["rows"][key]
    if (data["revision"]!=job["revision"] or row["current"]!=job["before"]
            or value==row["current"] or not valid(row,value)):
        raise ValueError()
    new=dict(cfg,local_revision=secrets.token_hex(12),links=dict(cfg.get("links",{})))
    if row["driver"]=="rtu":
        baud,parity,stop=value.split("/")
        new["links"][key]=dict(cfg["links"][key],baud=int(baud),parity=parity,stop=int(stop))
    else:
        host,port=value.split(":")
        if key:
            new["links"][key]=dict(cfg["links"][key],host=host,port=int(port))
        else:
            new.update(modbus=host,modbus_port=int(port))
    return new,row["driver"]


def schedule(edge,box,plan):
    job=edge.link_job
    if not job or "result" in job or job.get("running") or time.time()>=job["expires"]:
        return
    try:
        new,driver=proposal(edge.config,job)
        specs={r["point_id"]:r["edge"] for r in plan if r["edge"]["driver"]==driver
               and r["edge"].get("link","")==job["link"]}
        if not specs or specs!=job["specs"]:
            raise ValueError()
        first=next(iter(specs.values()))
        lane=edge.poller.connection(first) if driver=="rtu" else (driver,*edge.address(first,new))
        if lane not in edge.poller.tasks:
            job["running"]=True
            edge.poller.tasks[lane]=asyncio.create_task(check(edge,box,job,plan,edge.config,new,specs))
    except (KeyError,TypeError,ValueError):
        job["result"]=dict(id=job["id"],code="changed")


async def check(edge,box,job,plan,old,new,specs):
    def current():
        return (edge.link_job is job and edge.poller.current(plan,old)
                and time.time()<job["expires"])
    code="changed"
    try:
        path=edge.folder.parent/"site.json"
        if not current() or json.loads(path.read_text(encoding="utf8"))!=old:
            return
        code="read"
        for spec in specs.values():
            async with edge.poller.limit:
                if not current():
                    code="changed"
                    return
                words=await asyncio.to_thread(edge.read_words,spec,polling.size(spec),new)
                raw=registers.decode(words,spec.get("data_type","uint16"),spec.get("byte_order","big"))
                if not math.isfinite(raw*spec["multiplier"]):
                    return
        code="changed"
        with box.db as db:
            db.execute("BEGIN IMMEDIATE")
            if (not current() or local.get(db,"revision")!=job["revision"]
                    or json.loads(path.read_text(encoding="utf8"))!=old):
                return
            code="save"
            local.put(db,"revision",new["local_revision"])
            local.log(db,"config","중앙 통신 설정 적용 · "+(job["link"] or "기본"))
            write(path,new)
        edge.config=new
        edge.due.clear()
        code="ok"
    except Exception:
        # Never include driver errors or local paths in a status report.
        if code=="save":
            # A local edit may have acquired the lock after an SQLite commit failure.
            with box.db as db:
                db.execute("BEGIN IMMEDIATE")
                if json.loads(path.read_text(encoding="utf8"))==new:
                    write(path,old)
    finally:
        job["result"]=dict(id=job["id"],code=code)

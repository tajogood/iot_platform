"""Offline on-site console. Never expose credentials, relay arbitrary URLs or bind to LAN."""
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import sys
import time
import webbrowser

from gateway.local import cached_plan, get, log, put
from gateway.upgrade import write

ROOT=Path.home()/".larix-iot"
FIELDS=("modbus","modbus_port","bacnet","bacnet_port","local","mqtt","mqtt_port","prefix")
DEFAULTS=dict(modbus_port=502,bacnet_port=47808,mqtt_port=8883,prefix="larix/")


def profile():
    cfg=json.loads((ROOT/"site.json").read_text(encoding="utf8"))
    if not re.fullmatch("[a-z][a-z0-9_-]{1,47}",cfg["gid"]):
        raise ValueError()
    return cfg


def settings(cfg):
    return {k:cfg.get(k,DEFAULTS.get(k,"")) for k in FIELDS}


def change(db,cfg,body):
    from gateway.link_settings import policy
    if body["revision"]!=cfg.get("local_revision",""):
        raise ValueError()
    new={k:str(body["fields"][k]).strip() for k in FIELDS}
    for key in ("modbus","bacnet","local"):
        if new[key]:
            ip=ipaddress.IPv4Address(new[key])
            if ip.is_unspecified or ip.is_multicast or int(ip)==4294967295:
                raise ValueError()
    if new["bacnet"] and not new["local"]:
        raise ValueError()
    for key in ("modbus_port","bacnet_port","mqtt_port"):
        new[key]=int(new[key])
        if not 1<=new[key]<=65535:
            raise ValueError()
    if new["mqtt"] and (not re.fullmatch("[a-zA-Z0-9._-]{1,253}",new["mqtt"])
                        or not re.fullmatch("[a-zA-Z0-9_./-]{1,180}",new["prefix"])):
        raise ValueError()
    if cfg.get("username") or cfg.get("password"):
        if any(new[k]!=settings(cfg)[k] for k in ("mqtt","mqtt_port")):
            raise ValueError()
    entries=body.get("links",list(dict(item,id=name) for name,item in cfg.get("links",{}).items()))
    if not isinstance(entries,list) or len(entries)>64:
        raise ValueError()
    links={}
    for item in entries:
        name,driver=item["id"],item["driver"]
        if not re.fullmatch("[a-z][a-z0-9_-]{0,31}",name) or name in links:
            raise ValueError()
        if driver=="rtu":
            path=item["path"]
            pattern=r"COM[1-9][0-9]{0,2}" if os.name=="nt" else r"/dev/tty(USB|ACM|S|AMA)[0-9]{1,4}"
            baud,parity,stop=int(item["baud"]),item["parity"],int(item["stop"])
            if (not re.fullmatch(pattern,path) or any(v.get("path")==path for v in links.values())
                    or baud not in (1200,2400,4800,9600,19200,38400,57600,115200)
                    or parity not in ("N","E","O") or stop not in (1,2)):
                raise ValueError()
            links[name]=dict(driver=driver,path=path,baud=baud,parity=parity,stop=stop)
            continue
        host=ipaddress.IPv4Address(item["host"])
        port=int(item["port"])
        if (driver not in ("modbus","bacnet") or not 1<=port<=65535
                or host.is_multicast or host.is_unspecified or int(host)==4294967295
                or (driver=="bacnet" and not new["local"])):
            raise ValueError()
        links[name]=dict(driver=driver,host=str(host),port=port)
    new["links"]=links
    new["allow_link_changes"]=body.get("allow_changes") is True
    approved=policy(new,body.get("targets","")) if new["allow_link_changes"] else {}
    for name,values in approved.items():
        item=links[name] if name else dict(host=new["modbus"],port=new["modbus_port"])
        current=f"{item['host']}:{item['port']}"
        if current not in values:
            values.append(current)
        if len(values)>16:
            raise ValueError()
    new["approved_tcp"]=approved
    rev=secrets.token_hex(12)
    with db:
        db.execute("BEGIN IMMEDIATE")
        for row in cached_plan(db).get("rows",[]):
            edge=row["edge"]
            if edge.get("link") and links.get(edge["link"],{}).get("driver")!=edge["driver"]:
                raise ValueError()
        if profile()!=cfg:
            raise ValueError()
        write(ROOT/"site.json",dict(cfg,**new,local_revision=rev))
        put(db,"revision",rev)
        log(db,"config","통신 설정 변경 요청")


def retry(db,mid):
    with db:
        if not db.execute("UPDATE pending SET due=0 WHERE id=? AND due IS NULL",(mid,)).rowcount:
            raise ValueError()
        log(db,"queue",mid[:8]+" · 보류 해제 요청")


def status(db,cfg):
    now=time.time()
    worker=get(db,"worker",{})
    plan=cached_plan(db)
    sensors=[]
    last={r["point"]:dict(r) for r in db.execute("SELECT * FROM local_last")}
    for r in plan.get("rows",[]):
        pid=r["point_id"]
        sensors.append(dict(id=pid,data_type=r["edge"].get("data_type","uint16"),
                            byte_order=r["edge"].get("byte_order","big"),device=r["edge"].get("device",1),channel=r["edge"].get("channel"),function=r["edge"].get("function",4),link=r["edge"].get("link",""),driver=r["edge"]["driver"],seconds=r["seconds"],
                            error=pid in worker.get("errors",[]),last=last.get(pid)))
    counts=db.execute("""SELECT count(*) AS total,count(CASE WHEN due IS NULL THEN 1 END) AS held,
           count(CASE WHEN due IS NOT NULL AND attempts>0 THEN 1 END) AS retrying FROM pending""").fetchone()
    queue=[]
    for r in db.execute("""SELECT id,body,attempts,reason,due,queued FROM pending
                           ORDER BY (due IS NULL) DESC,queued LIMIT 100"""):
        item=dict(r)
        readings=json.loads(item.pop("body"))["readings"]
        item["points"]=[x.get("point_id","?") for x in readings]
        queue.append(item)
    events=[dict(r) for r in db.execute("SELECT * FROM local_events ORDER BY rowid DESC LIMIT 100")]
    revision=cfg.get("local_revision","")
    return dict(gid=cfg["gid"],now=now,version=get(db,"version","—"),worker=worker.get("at"),recovery=worker.get("recovery"),polling=worker.get("polling"),
                link=get(db,"heartbeat",{}),sync=plan.get("at"),sensors=sensors,counts=dict(counts),
                allow_changes=cfg.get("allow_link_changes",False),
                targets="\n".join(k+"="+v for k,items in cfg.get("approved_tcp",{}).items() for v in items),
                queue=queue,events=events,links=cfg.get("links",{}),fields=settings(cfg),revision=revision,
                applied=worker.get("revision","")==revision,locked=bool(cfg.get("username") or cfg.get("password")))


def request(action,body):
    cfg=profile()
    path=ROOT/"state"/("http-"+cfg["gid"]+".db")
    if not path.exists():
        return dict(error="수집기를 먼저 시작하세요. 저장된 현장 기록이 없습니다.")
    with closing(sqlite3.connect(path,timeout=3)) as db:
        db.row_factory=sqlite3.Row
        if action=="/settings":
            change(db,cfg,body)
            cfg=profile()
        elif action=="/retry":
            retry(db,body["id"])
        return status(db,cfg)


class Console(BaseHTTPRequestHandler):
    timeout=5

    def log_message(self,*args):
        pass

    def reply(self,code,data):
        page=isinstance(data,bytes)
        raw=data if page else json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type",("text/html" if page else "application/json")+"; charset=utf-8")
        self.send_header("Content-Length",str(len(raw)))
        self.send_header("Cache-Control","no-store")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy","default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path!="/" or self.headers.get("Host")!=self.server.host:
            return self.reply(404,{})
        self.reply(200,Path(__file__).with_name("console.html").read_bytes())

    def do_POST(self):
        if (self.headers.get("Host")!=self.server.host or self.headers.get("Origin")!="http://"+self.server.host
                or self.path not in ("/status","/retry","/settings")
                or not secrets.compare_digest(self.headers.get("X-Session","").encode(),self.server.token.encode())):
            return self.reply(403,dict(error="세션이 유효하지 않습니다. 현장 콘솔을 다시 여세요."))
        try:
            size=int(self.headers.get("Content-Length","0"))
            if not 0<size<98304:
                raise ValueError()
            self.reply(200,request(self.path,json.loads(self.rfile.read(size))))
        except (KeyError,ValueError,TypeError):
            self.reply(400,dict(error="입력값 또는 변경된 상태를 확인하고 다시 시도하세요."))
        except (OSError,sqlite3.Error):
            self.reply(503,dict(error="설정 파일과 수집기 버전, 로컬 저장소 상태를 확인하세요."))


if __name__=="__main__":
    os.umask(0o077)
    if not (ROOT/"site.json").is_file():
        sys.exit("먼저 설치 마법사에서 장비 설정을 저장하세요.")
    with HTTPServer(("127.0.0.1",0),Console) as server:
        server.host="127.0.0.1:"+str(server.server_port)
        server.token=secrets.token_urlsafe(32)
        server.timeout=2
        url="http://"+server.host+"/#"+server.token
        print("현장 콘솔 · 60분 유효 · 공유 금지",url,flush=True)
        if os.name=="nt" or os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY"):
            webbrowser.open(url)
        end=time.monotonic()+3600
        while time.monotonic()<end:
            server.handle_request()

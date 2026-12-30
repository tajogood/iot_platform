"""Short-lived administrator discovery. Never feed candidates into readings."""
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
import json
import math
import os
import re
from threading import Event, Lock, Thread
from time import monotonic

from fastapi import HTTPException, Response
import paho.mqtt.client as mqtt

from server.external_mqtt import HOST, PREFIX, allowed, configure_tls
from server.ingest import connect
from server.registry import manage
from transport import SITE

cache = OrderedDict()
guard = Lock()
POINT = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){3}")
SENSITIVE = re.compile(r"password|secret|token|credential|authorization|api[_-]?key|private[_-]?key",re.I)


def observe(gateway, point="", topic="", path=""):
    key = (gateway,point,topic,path)
    now = datetime.now(timezone.utc)
    with guard:
        old = cache.pop(key,None)
        count = old["count"] if old and now-old["seen"]<timedelta(minutes=15) else 0
        cache[key] = dict(gateway=gateway,point=point,topic=topic,path=path,seen=now,count=count+1)
        if len(cache)>300:
            cache.popitem(last=False)


def observe_gateway(gid,readings,unknown):
    now = datetime.now(timezone.utc)
    for r in readings:
        if (r.point_id in unknown and len(r.point_id)<=150 and POINT.fullmatch(r.point_id)
                and now-timedelta(days=7)<=r.ts<=now+timedelta(seconds=5)
                and r.quality=="good" and r.value is not None):
            observe(gid,point=r.point_id)


def numeric_paths(data, parent="", depth=0):
    if depth>=8 or not isinstance(data,dict):
        return
    for name,value in data.items():
        path = parent+"."+name if parent else name
        if len(path)>120 or not re.fullmatch(r"[\w-]+",name) or SENSITIVE.search(name):
            continue
        if isinstance(value,dict):
            yield from numeric_paths(value,path,depth+1)
        elif isinstance(value,(int,float)) and math.isfinite(value):
            yield path


class Scanner:
    """A separate subscriber avoids duplicate delivery to the production writer."""
    def __init__(self):
        self.lock = Lock()
        self.done = Event()
        self.running = False
        self.status = "대기"
        self.deadline = 0

    def describe(self):
        with self.lock:
            return dict(status=self.status,running=self.running,
                        remaining=max(0,math.ceil(self.deadline-monotonic())) if self.running else 0,
                        prefix=PREFIX if HOST and allowed(PREFIX+"test") else "")

    def start(self):
        if not allowed(PREFIX+"test"):
            raise HTTPException(422,"외부 MQTT 접속 정보와 접두어를 설정하세요")
        with self.lock:
            if self.running:
                raise HTTPException(409,"이미 탐색 중입니다")
            self.running = True
            self.deadline = monotonic()+60
            self.status = "연결 중"
            self.done.clear()
            Thread(target=self.run,daemon=True).start()

    def stop(self):
        self.done.set()

    def state(self,status,finish=False):
        with self.lock:
            self.status = status
            if finish:
                self.stop()

    def connected(self,client,userdata,flags,reason,properties):
        if reason.is_failure or client.subscribe(PREFIX+"#",qos=0)[0]:
            self.state("연결 또는 구독 실패",True)
        else:
            self.state("구독 요청 중")

    def subscribed(self,client,userdata,mid,reasons,properties):
        if not reasons or any(r.is_failure for r in reasons):
            self.state("구독 거절 · 브로커 권한 확인",True)
        else:
            self.state("탐색 중")

    def message(self,client,userdata,msg):
        if self.done.is_set() or monotonic()>=self.deadline or msg.retain or len(msg.payload)>65536:
            return
        try:
            topic = msg.topic
            if len(topic)>256 or topic!=topic.strip() or not allowed(topic):
                return
            for index,path in enumerate(numeric_paths(json.loads(msg.payload))):
                if index>=32:
                    break
                observe("_mqtt",topic=topic,path=path)
        except (ValueError,OverflowError,RecursionError):
            return

    def run(self):
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        try:
            configure_tls(client)
            client.on_connect = self.connected
            client.on_subscribe = self.subscribed
            client.on_message = self.message
            client.on_connect_fail = lambda *_: self.state("브로커 연결 실패",True)
            client.on_disconnect = lambda *_: self.state("연결 끊김",True) if not self.done.is_set() else None
            client.connect_async(HOST,int(os.getenv("FIELD_MQTT_PORT","8883")))
            client.loop_start()
            self.done.wait(max(0,self.deadline-monotonic()))
        except Exception:
            self.state("탐색 실패 · TLS 설정 확인",True)
        finally:
            self.done.set()
            try:
                client.disconnect()
                client.loop_stop()
            finally:
                with self.lock:
                    if self.status in ("연결 중","구독 요청 중","탐색 중"):
                        self.status = "탐색 종료"
                    self.running = False


scanner = Scanner()


@manage.post("/sensors/discovery/start")
def start():
    scanner.start()
    return scanner.describe()


@manage.post("/sensors/discovery/stop")
def stop():
    scanner.stop()
    return scanner.describe()


@manage.get("/sensors/discovery")
def listing(response:Response):
    response.headers["Cache-Control"]="no-store"
    cutoff = datetime.now(timezone.utc)-timedelta(minutes=15)
    with guard:
        while cache and next(iter(cache.values()))["seen"]<cutoff:
            cache.popitem(last=False)
        items = list(reversed(cache.values()))
    with connect() as db:
        gateways = {r["gateway_id"] for r in db.execute(
            "SELECT gateway_id FROM push_gateways WHERE site_id=%s AND enabled",(SITE,))}
        rows = db.execute("""SELECT point_id,spec->>'topic' AS topic,spec->>'value_path' AS path
            FROM points WHERE site_id=%s AND (point_id=ANY(%s) OR
            (spec->>'gateway_id'='_mqtt' AND spec->>'topic'=ANY(%s)))""",
            (SITE,[r["point"] for r in items],[r["topic"] for r in items])).fetchall()
    ids = {r["point_id"] for r in rows}
    fields = {(r["topic"],r["path"]) for r in rows}
    return dict(scan=scanner.describe(),items=[r for r in items if
        ((r["gateway"] in gateways and r["point"] not in ids) or
         (r["gateway"]=="_mqtt" and (r["topic"],r["path"]) not in fields))])

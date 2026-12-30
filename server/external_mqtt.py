"""One optional, TLS-only, subscribe-only connection to a field broker."""
import asyncio
from datetime import datetime, timezone
import logging
import os
from pathlib import Path
from threading import Lock
from uuid import uuid4

import paho.mqtt.client as mqtt

from server.direct import extract_value
from server.gateways import Batch, PushReading
from server.ingest import connect, store_message
from transport import SITE

HOST=os.getenv("FIELD_MQTT_HOST","").strip()
PREFIX=os.getenv("FIELD_MQTT_PREFIX","").strip()
ACTIVE="""site_id=%s AND source='push' AND spec->>'gateway_id'='_mqtt'
          AND state IN ('testing','operating','maintenance')"""
log=logging.getLogger(__name__)


def allowed(topic):
    return bool(HOST and PREFIX.endswith("/") and topic.startswith(PREFIX)
                and len(topic)>len(PREFIX) and not any(c in topic for c in ("+","#","\x00")))


def configure_tls(client):
    username=os.getenv("FIELD_MQTT_USER")
    if username:
        client.username_pw_set(username,os.getenv("FIELD_MQTT_PASSWORD"))
    ca=Path("certs/field-ca.crt")
    client.tls_set(str(ca) if ca.is_file() else None)


def topics():
    with connect() as db:
        rows=db.execute("SELECT DISTINCT spec->>'topic' AS topic FROM points WHERE "+ACTIVE,(SITE,))
        return {r["topic"] for r in rows if r["topic"] and allowed(r["topic"])}


def persist(topic,raw):
    now=datetime.now(timezone.utc)
    bad=[]
    with connect() as db:
        rows=db.execute("SELECT point_id,spec FROM points WHERE "+ACTIVE+
                        " AND spec->>'topic'=%s ORDER BY point_id FOR SHARE",(SITE,topic)).fetchall()
        for row in rows:
            pid=row["point_id"]
            try:
                value=extract_value(raw,row["spec"])
            except (ValueError,KeyError,TypeError,OverflowError,RecursionError):
                bad.append(pid)
                continue
            sample=PushReading(point_id=pid,ts=now,value=value,quality="good")
            packet=Batch(message_id=uuid4(),gateway_id="mqtt:"+pid,readings=[sample])
            store_message(db,packet,raw)
    return bad


class Subscriber:
    def __init__(self):
        self.lock=Lock()
        self.status="연결 대기" if HOST else "미설정"
        self.pending={}
        self.subscribed=set()
        self.rejected=set()
        self.errors={}
        self.last_seen={}

    def describe(self):
        with self.lock:
            return dict(status=self.status,prefix=PREFIX,subscribed=sorted(self.subscribed),
                        rejected=sorted(self.rejected),errors=self.errors.copy(),last_seen=self.last_seen.copy())

    def reset(self,status):
        with self.lock:
            self.status=status
            self.pending.clear()
            self.subscribed.clear()
            self.rejected.clear()

    def on_connect(self,client,userdata,flags,reason,properties):
        self.reset("접속 거절" if reason.is_failure else "연결됨")

    def on_disconnect(self,client,userdata,flags,reason,properties):
        self.reset("재연결 대기")

    def on_subscribe(self,client,userdata,mid,reasons,properties):
        with self.lock:
            topic=self.pending.pop(mid,None)
            if topic:
                if not reasons or any(r.is_failure for r in reasons):
                    self.rejected.add(topic)
                else:
                    self.subscribed.add(topic)
                    self.rejected.discard(topic)

    def sync(self,client):
        desired=topics()
        with self.lock:
            if self.status!="연결됨":
                return
            self.rejected.intersection_update(desired)
            for topic in self.subscribed-desired:
                rc,_=client.unsubscribe(topic)
                if not rc:
                    self.subscribed.remove(topic)
                    self.last_seen.pop(topic,None)
                    self.errors.pop(topic,None)
            for topic in desired-self.subscribed-set(self.pending.values()):
                rc,mid=client.subscribe(topic,qos=1)
                if not rc:
                    self.pending[mid]=topic

    def on_message(self,client,userdata,msg):
        if msg.retain or not allowed(msg.topic):
            return
        try:
            if len(msg.payload)>65536:
                error="64 KiB 초과"
            else:
                bad=persist(msg.topic,msg.payload)
                error="JSON 경로·값 확인 · "+", ".join(bad[:3]) if bad else ""
        except Exception:
            log.exception("External MQTT storage failed")
            error="저장 실패"
        with self.lock:
            self.last_seen[msg.topic]=datetime.now(timezone.utc)
            if error:
                self.errors[msg.topic]=error
            else:
                self.errors.pop(msg.topic,None)

    async def run(self):
        if not HOST:
            return
        if not allowed(PREFIX+"test"):
            self.reset("토픽 접두어 설정 확인")
            return
        client=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        try:
            configure_tls(client)
            client.on_connect=self.on_connect
            client.on_disconnect=self.on_disconnect
            client.on_connect_fail=lambda *_: self.reset("연결 실패 · 재시도 중")
            client.on_subscribe=self.on_subscribe
            client.on_message=self.on_message
            client.reconnect_delay_set(1,30)
            client.connect_async(HOST,int(os.getenv("FIELD_MQTT_PORT","8883")))
            client.loop_start()
        except Exception:
            self.reset("TLS 또는 접속 설정 확인")
            log.exception("External MQTT configuration failed")
            return
        try:
            while True:
                if client.is_connected():
                    try:
                        await asyncio.to_thread(self.sync,client)
                    except Exception:
                        log.exception("External MQTT subscription refresh failed")
                await asyncio.sleep(3)
        finally:
            client.disconnect()
            await asyncio.to_thread(client.loop_stop)


subscriber=Subscriber()

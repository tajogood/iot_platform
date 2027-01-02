"""Site-local read-only drivers. Remote changes require a local policy."""
import asyncio
import json
import logging
import math
import os
from pathlib import Path
from queue import Queue, Empty
import threading
import time

from gateway import link_settings, local, registers, polling
from gateway.outbox import Outbox, utc


def serial_available():
    try:
        import serial
        return hasattr(serial,"serial_for_url")
    except ImportError:
        return False


class Edge:
    def __init__(self, folder, gid, config):
        self.folder, self.gid, self.config = folder, gid, config
        self.db = None
        self.plan = []
        self.deadline = 0
        self.errors = set()
        self.update_error = os.getenv("LARIX_UPDATE_ERROR","")
        self.ota = bool(config.get("public_key") and os.getenv("LARIX_MANAGED"))
        self.events = Queue(maxsize=1024)
        self.bus = None
        self.bac = None
        self.topics = set()
        self.due = {}
        from gateway.opcua_driver import Catalog
        self.ua = Catalog()
        self.poller = polling.Poller(self)
        self.probe = None
        self.link_job = None
        self.ha_role=""
        self.request_at=None
        self.collected_at=self.sent_at=time.monotonic()
        self.managed=os.getenv("LARIX_MANAGED")=="1"
        self.restarts=int(os.getenv("LARIX_RESTART_COUNT","0")) if self.managed else 0
        self.last_exit=os.getenv("LARIX_LAST_EXIT","") if self.managed else ""
        self.fast={}
        self.watch_count=0
        self.offline_since=None
        self.link_failures=0
        self.reconnections=0

    def recovery(self):
        return dict(**self.poller.recovery(),managed=self.managed,
                    restarts=self.restarts,last_exit=self.last_exit,reconnections=self.reconnections,retry_count=self.link_failures)

    def stalled(self,now):
        if now-self.collected_at>=90:
            return 75
        if now-self.sent_at>=180:
            return 76
        return None

    def watch(self):
        # Only supervised processes can safely exit for recovery.
        while self.managed:
            time.sleep(5)
            code=self.stalled(time.monotonic())
            if code:
                os._exit(code)


    def link_result(self):
        job=self.link_job
        return job.get("result") if job and time.time()<job["expires"] else None

    def queue_probe(self,task):
        # Only the current plan supplies the actual read parameters.
        row=next((r for r in self.plan if r["point_id"]==task.get("point_id")),None)
        if (not row or row["edge"]!=task.get("edge")
                or row["edge"]["driver"] not in ("modbus","rtu")):
            row=None
        self.probe=dict(id=task["id"],row=row,expires=task["expires"],config=self.config)

    def probe_result(self):
        probe=self.probe
        return probe.get("result") if probe and time.time()<probe["expires"] else None

    def health(self):
        ready=serial_available()
        peer=self.config.get("ha_peer","")
        tcp=[k for k,v in self.config.get("links",{}).items() if v["driver"]=="modbus"]
        if self.config.get("modbus"):
            tcp.append("")
        return dict(watches=self.watch_count,fast_count=len(self.fast),ua=self.ua.report,ha_peer=peer,ha_tcp=tcp if peer and time.monotonic()-self.collected_at<20 else [],recovery=self.recovery(),link_result=self.link_result(),catalog=link_settings.catalog(self.config),can_probe=True,probe_result=self.probe_result(),typed_modbus=True,rtu=ready,links={k:v["driver"] for k,v in self.config.get("links",{}).items()
                                    if ready or v["driver"]!="rtu"},integrated=True,inputs=len(self.plan),errors=len(self.errors),
                    ota=self.ota,update_error=self.update_error)

    def period(self,row):
        entry=self.fast.get(row["point_id"])
        if entry and self.offline_since and not self.ha_role and not self.config.get("ha_peer"):
            return min(row["seconds"],entry[0])
        return row["seconds"]

    def sync(self, code, reply, endpoint, agent):
        if code==0 or code>=500:
            self.offline_since=self.offline_since or time.time()
        else:
            self.offline_since=None
        if code==200:
            if self.link_failures:
                self.reconnections+=1
            self.link_failures=0
        else:
            self.link_failures+=1
        if code in (401,403) or (code==200 and self.link_job and
                                  (reply.get("agent_task") or {}).get("id")!=self.link_job["id"]):
            self.link_job=None
        if code in (401,403):
            self.probe = None
            self.plan = []
            self.deadline = 0
        if code == 200:
            if self.probe and (reply.get("agent_task") or {}).get("id")!=self.probe["id"]:
                self.probe=None
            inputs = reply.get("inputs",[])
            lease=reply.get("ha")
            peer=self.config.get("ha_peer","")
            self.ha_role=lease["role"] if lease else ""
            if lease:
                if (not peer or lease.get("main") not in (self.gid,peer)
                        or lease["role"]!="active" or not lease.get("generation")):
                    inputs=[]
                else:
                    inputs=[dict(r,generation=lease["generation"]) for r in inputs
                            if r["edge"]["driver"]=="modbus"]
            # Count from request start so a slow response never extends ownership.
            start=self.request_at if self.request_at is not None else time.monotonic()
            until=start+(30 if lease or peer else 86400)
            if inputs != self.plan:
                self.deadline=0
                self.plan = inputs
            self.deadline=until
        if self.db is not None:
            local.heartbeat(self.db,self,code)
        if code != 200:
            return
        if os.getenv("LARIX_MANAGED"):
            from gateway.upgrade import confirm, stage
            confirm(agent)
            task = reply.get("agent_task")
            if task and task["action"]=="update" and self.ota:
                try:
                    stage(endpoint,task,agent,self.config["public_key"])
                except Exception:
                    self.update_error="서명 또는 설치 검증 실패"
                    logging.exception("Update rejected")

    def start(self):
        def worker():
            while True:
                try:
                    asyncio.run(self.collect())
                except Exception:
                    logging.exception("Collection interrupted")
                    time.sleep(5)
        self.collected_at=self.sent_at=time.monotonic()
        threading.Thread(target=worker,daemon=True).start()
        if self.managed:
            threading.Thread(target=self.watch,daemon=True).start()

    def address(self,spec,config=None):
        config=self.config if config is None else config
        driver=spec["driver"]
        if spec.get("link"):
            link=config.get("links",{}).get(spec["link"])
            if not link or link["driver"]!=driver:
                raise ValueError("Unknown local device")
            return link["host"],int(link["port"])
        return config[driver],int(config.get(driver+"_port",502 if driver=="modbus" else 47808))

    def modbus(self, spec):
        words=self.read_words(spec,polling.size(spec),self.config)
        return registers.decode(words,spec.get("data_type","uint16"),spec.get("byte_order","big"))

    def read_words(self,spec,count,config):
        from pymodbus.client import ModbusTcpClient, ModbusSerialClient
        if spec.get("driver")=="rtu":
            bus=config["links"][spec["link"]]
            if bus["driver"]!="rtu" or not 1<=spec["device"]<=247:
                raise ValueError("Invalid serial bus or unit")
            client=ModbusSerialClient(bus["path"],baudrate=bus["baud"],parity=bus["parity"],
                                      bytesize=8,stopbits=bus["stop"],timeout=1,retries=0)
        else:
            host,port=self.address(dict(spec,driver="modbus"),config)
            client=ModbusTcpClient(host,port=port,timeout=2,retries=0)
        try:
            if spec.get("driver")=="rtu":
                if not client.connect():
                    raise OSError("Serial port unavailable")
                # Each poll opens a new client, so leave a frame gap even across units.
                time.sleep(max(0.00175,3.5*(9+(bus["parity"]!="N")+bus["stop"])/bus["baud"]))
            read={3:client.read_holding_registers,4:client.read_input_registers}[spec.get("function",4)]
            result=read(spec["channel"],count=count,device_id=spec["device"])
            if result.isError():
                raise polling.Rejected("Modbus exception",getattr(result,"exception_code",None))
            if len(result.registers)!=count:
                raise polling.Rejected("Incomplete Modbus response",None,short=True)
            return result.registers
        finally:
            client.close()

    async def bacnet(self, spec):
        host,port=self.address(dict(spec,driver="bacnet"))
        if self.bac is None:
            from bacpypes3.app import Application
            from bacpypes3.argparse import SimpleArgumentParser
            args=SimpleArgumentParser().parse_args(["--name","larix","--instance",str(self.config.get("instance",602)),
                                                     "--address",self.config["local"]+":47811"])
            self.bac=Application.from_args(args)
        return await asyncio.wait_for(self.bac.read_property(
            host+":"+str(port), "analog-value,"+str(spec["channel"]), "present-value"),3)

    def mqtt(self, topics):
        if self.bus and topics==self.topics:
            return
        if self.bus:
            self.bus.disconnect()
            self.bus.loop_stop()
            self.bus=None
        if not topics:
            return
        import paho.mqtt.client as mqtt
        bus=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        bus.tls_set(ca_certs=self.config.get("ca") or None)
        if self.config.get("username"):
            bus.username_pw_set(self.config["username"],self.config.get("password"))
        def connected(client, userdata, flags, reason, props):
            if not reason.is_failure:
                client.subscribe([(t,1) for t in sorted(topics)])
        def receive(client, userdata, message):
            if not message.retain and len(message.payload)<=256 and not self.events.full():
                self.events.put_nowait((message.topic,message.payload,utc()))
        bus.on_connect, bus.on_message = connected, receive
        bus.connect_async(self.config["mqtt"],int(self.config.get("mqtt_port",8883)))
        bus.loop_start()
        self.bus,self.topics=bus,topics

    def save(self, box, row, raw, ts):
        box.add([self.reading(row,raw,ts)])

    def reading(self, row, raw, ts):
        pid=row["point_id"]
        try:
            value=float(raw)*row["edge"]["multiplier"]
            if not math.isfinite(value):
                raise ValueError()
            self.errors.discard(pid)
        except (TypeError,ValueError,OverflowError):
            self.errors.add(pid)
            value=None
        reading=dict(point_id=pid,ts=ts,value=value,quality="good" if value is not None else "comm_error")
        if row.get("generation"):
            reading["_generation"]=row["generation"]
        return reading

    async def cycle(self, box, wait=True):
        await self.poller.reap()
        plan=self.plan if time.monotonic()<self.deadline else []
        if self.poller.plan is not plan:
            previous={r["point_id"]:r for r in self.poller.plan or []}
            same={r["point_id"] for r in plan if previous.get(r["point_id"])==r}
            self.errors.intersection_update(same)
            self.due={k:v for k,v in self.due.items() if k in same}
        link_settings.schedule(self,box,plan)
        self.ua.schedule(self)
        self.poller.dispatch(box,plan)
        if wait:
            await self.poller.reap(True)
        subs={}
        if self.plan is not plan or time.monotonic()>=self.deadline:
            self.mqtt(set())
            return
        for row in plan:
            pid,spec=row["point_id"],row["edge"]
            if spec["driver"]=="mqtt":
                if self.config.get("mqtt") and spec["topic"].startswith(self.config.get("prefix") or "larix/"):
                    subs.setdefault(spec["topic"],[]).append(row)
                else:
                    self.errors.add(pid)
        try:
            self.mqtt(set(subs))
        except Exception:
            self.errors.update(r["point_id"] for rows in subs.values() for r in rows)
            return
        for _ in range(100):
            try:
                topic,raw,ts=self.events.get_nowait()
            except Empty:
                break
            for row in subs.get(topic,[]):
                self.save(box,row,raw,ts)
        if self.bus and not self.bus.is_connected():
            self.errors.update(r["point_id"] for rows in subs.values() for r in rows)

    def refresh(self,db):
        rev=local.get(db,"revision","")
        if rev and rev!=self.config.get("local_revision"):
            cfg=json.loads((self.folder.parent/"site.json").read_text(encoding="utf8"))
            if cfg.get("local_revision")==rev and local.identity(cfg)==local.identity(self.config):
                self.mqtt(set())
                self.events=Queue(maxsize=1024)
                if self.bac:
                    self.bac.close()
                    self.bac=None
                if cfg.get("ha_peer","")!=self.config.get("ha_peer",""):
                    self.deadline=0
                    self.plan=[]
                self.config=cfg
                self.due.clear()
                self.errors.clear()
                with db:
                    local.log(db,"config","현장 통신 설정 적용")
        local.worker(db,self)

    async def collect(self):
        box=Outbox(self.folder/("http-"+self.gid+".db"),self.gid)
        tick=0
        try:
            while True:
                if time.monotonic()>=tick:
                    self.refresh(box.db)
                    tick=time.monotonic()+5
                await self.cycle(box,wait=False)
                self.collected_at=time.monotonic()
                await asyncio.sleep(.25)
        finally:
            await self.poller.close()
            box.db.close()
            if self.bac:
                self.bac.close()
                self.bac=None
            self.mqtt(set())

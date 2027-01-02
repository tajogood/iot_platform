"""Schedule due reads by physical connection. Only I/O runs outside the event loop."""
import asyncio
from collections import defaultdict
import time

from gateway import registers
from gateway.outbox import utc

MAX_WORDS = 125
MAX_PARALLEL = 8


class Rejected(Exception):
    """A Modbus exception response, distinct from no response."""
    def __init__(self,message="Rejected",exception=None,short=False):
        super().__init__(message)
        self.exception=exception
        self.short=short


def size(spec):
    return registers.width(spec.get("data_type","uint16"),spec.get("byte_order","big"),spec["channel"])


def blocks(rows):
    """Rows already share endpoint, unit and function. Never bridge a gap or split a value."""
    group = []
    for row in sorted(rows, key=lambda r:r["edge"]["channel"]):
        spec = row["edge"]
        start = spec["channel"]
        end = start + size(spec)
        if group and (start > stop or end - base > MAX_WORDS):
            yield group, stop - base
            group = []
        if not group:
            base, stop = start, end
        stop = max(stop,end)
        group.append(row)
    if group:
        yield group, stop - base


class Poller:
    def __init__(self, edge):
        self.edge = edge
        self.limit = asyncio.Semaphore(MAX_PARALLEL)
        self.recovered = 0
        self.verified = self.discarded = 0
        self.tasks = {}
        self.failures = {}
        self.single = set()
        self.reads = self.merged = self.fallbacks = 0
        self.plan = self.config = None

    def recovery(self):
        # Report counts only. Physical addresses and serial paths stay local.
        now=time.monotonic()
        failures=self.failures.copy()
        return dict(isolated=sum(n>=6 for n,_ in failures.values()),
                    waiting=sum(until>now for _,until in failures.values()),
                    restored=self.recovered,verified=self.verified,discarded=self.discarded)

    def stats(self):
        now = time.monotonic()
        return dict(reads=self.reads, merged=self.merged, fallbacks=self.fallbacks,
                    waiting=sum(until>now for _,until in self.failures.values()))

    def current(self, plan, config):
        return (self.edge.plan is plan and self.edge.config is config
                and time.monotonic() < self.edge.deadline)

    def connection(self,spec):
        driver=spec["driver"]
        if driver=="rtu":
            bus=self.edge.config["links"][spec["link"]]
            if bus["driver"]!="rtu":
                raise ValueError("Missing serial bus")
            return driver,bus["path"]
        if driver=="modbus":
            return driver,*self.edge.address(spec)
        if driver in ("bacnet","opcua"):
            return (driver,)
        raise ValueError("Unsupported connection")

    def schedule_probe(self,plan):
        probe=self.edge.probe
        if not probe or "result" in probe or "started" in probe or time.time()>=probe["expires"]:
            return
        row=probe["row"]
        if not row or row not in plan or probe["config"] is not self.edge.config:
            probe["result"]=dict(id=probe["id"],code="changed",words=[],elapsed_ms=0)
            return
        try:
            lane=self.connection(row["edge"])
        except (KeyError,ValueError,TypeError):
            probe["result"]=dict(id=probe["id"],code="config",words=[],elapsed_ms=0)
            return
        if lane not in self.tasks:
            probe["started"]=True
            self.tasks[lane]=asyncio.create_task(self.probe_once(probe))

    async def probe_once(self,probe):
        from pymodbus.exceptions import ModbusIOException, ConnectionException
        edge=self.edge
        def valid():
            return (edge.probe is probe and time.time()<probe["expires"]
                    and time.monotonic()<edge.deadline and edge.config is probe["config"]
                    and probe["row"] in edge.plan)
        spec=probe["row"]["edge"]
        result=dict(id=probe["id"],words=[],elapsed_ms=0,code="changed")
        async with self.limit:
            if valid():
                start=time.monotonic()
                try:
                    words=await asyncio.to_thread(edge.read_words,spec,size(spec),probe["config"])
                    result.update(code="ok",words=words)
                except Rejected as err:
                    result.update(code="short" if err.short else "rejected",exception=err.exception)
                except (TimeoutError,ModbusIOException):
                    result["code"]="timeout"
                except (ConnectionException,ConnectionError):
                    result["code"]="connection"
                except Exception:
                    result["code"]="io"
                result["elapsed_ms"]=min(150000,round((time.monotonic()-start)*1000))
        if not valid():
            result=dict(id=probe["id"],words=[],elapsed_ms=0,code="changed")
        probe["result"]=result

    def dispatch(self, box, plan):
        edge = self.edge
        now = time.monotonic()
        if self.plan is not plan or self.config is not edge.config:
            isolated={k for k,(n,_) in self.failures.items() if n>=6}
            if self.config is not edge.config:
                self.failures.clear()
            elif self.failures:
                # An unrelated sensor edit must not bypass a failing unit's cooldown.
                active=set()
                for row in plan:
                    spec=row["edge"]
                    if spec["driver"] in ("modbus","rtu"):
                        try:
                            active.add((self.connection(spec),spec.get("device",1)))
                        except (KeyError,ValueError,TypeError):
                            continue
                self.failures={k:v for k,v in self.failures.items() if k in active}
            self.discarded+=len(isolated-self.failures.keys())
            self.plan, self.config = plan, edge.config
            self.single.clear()
        self.schedule_probe(plan)
        lanes = defaultdict(lambda:defaultdict(list))
        for row in plan:
            spec, pid = row["edge"], row["point_id"]
            driver = spec["driver"]
            if driver == "mqtt" or now < edge.due.get(pid,0):
                continue
            try:
                lane = self.connection(spec)
            except (KeyError,ValueError,TypeError):
                edge.due[pid] = now + row["seconds"]
                edge.save(box,row,None,utc())
                continue
            unit = spec.get("device",1)
            if lane in self.tasks or now < self.failures.get((lane,unit),(0,0))[1]:
                continue
            # Separate logical links even when they share the same IP or serial bus.
            lanes[lane][unit,spec.get("function",4),spec.get("link","")].append(row)
        for lane, groups in lanes.items():
            self.tasks[lane] = asyncio.create_task(self.run(box,plan,edge.config,lane,groups))

    async def reap(self, wait=False):
        for lane, task in list(self.tasks.items()):
            if wait or task.done():
                del self.tasks[lane]
                await task

    async def close(self):
        for task in self.tasks.values():
            task.cancel()
        await asyncio.gather(*self.tasks.values(),return_exceptions=True)
        self.tasks.clear()
        self.limit = asyncio.Semaphore(MAX_PARALLEL)

    async def run(self, box, plan, config, lane, groups):
        edge = self.edge
        for (unit,fc,link), rows in groups.items():
            if not self.current(plan,config):
                return
            if lane[0]=="opcua":
                from gateway.opcua_driver import read
                try:
                    values=await asyncio.wait_for(read(config["ua_url"],edge.folder.parent,edge.ua.lookup,rows),15)
                except Exception:
                    values={}
                if self.current(plan,config):
                    ts=utc()
                    box.add_individual([edge.reading(r,values.get(r["edge"]["ua_tag"]),ts) for r in rows])
                    for row in rows:
                        edge.due[row["point_id"]]=time.monotonic()+edge.period(row)
                continue
            if lane[0]=="bacnet":
                for row in rows:
                    if not self.current(plan,config):
                        return
                    try:
                        raw = await edge.bacnet(row["edge"])
                    except Exception:
                        raw = None
                    if self.current(plan,config):
                        edge.due[row["point_id"]] = time.monotonic()+edge.period(row)
                        edge.save(box,row,raw,utc())
                continue
            key = (lane,unit)
            for group,count in blocks(rows):
                if not self.current(plan,config):
                    return
                if self.failures.get(key,(0,0))[1] > time.monotonic():
                    for row in group:
                        edge.save(box,row,None,utc())
                        edge.due[row["point_id"]] = time.monotonic()+edge.period(row)
                    continue
                await self.read(box,plan,config,key,fc,group,count)

    async def read(self, box, plan, config, key, fc, group, count):
        spec = group[0]["edge"]
        mode = (key,fc)
        isolated=self.failures.get(key,(0,0))[0]>=6
        if mode not in self.single or len(group)==1:
            async with self.limit:
                if not self.current(plan,config):
                    return
                self.reads += 1
                try:
                    words = await asyncio.to_thread(self.edge.read_words,spec,count,config)
                except Rejected:
                    words = None
                    if len(group)>1 and self.current(plan,config):
                        self.single.add(mode)
                        self.fallbacks += 1
                except Exception:
                    if not self.current(plan,config):
                        return
                    n = min(6,self.failures.get(key,(0,0))[0]+1)
                    self.failures[key] = (n,time.monotonic()+(300 if n>=6 else 2**n))
                    words = None
                else:
                    if not self.current(plan,config):
                        return
                    self.merged += len(group)-1
        if not self.current(plan,config):
            return
        if len(group)>1 and mode in self.single:
            for row in group:
                if not self.current(plan,config):
                    return
                if self.failures.get(key,(0,0))[1] > time.monotonic():
                    return
                await self.read(box,plan,config,key,fc,[row],size(row["edge"]))
            return
        ts, finished = utc(), time.monotonic()
        readings = []
        for row in group:
            item = row["edge"]
            offset = item["channel"]-spec["channel"]
            value = None
            if words is not None:
                try:
                    value = registers.decode(words[offset:offset+size(item)],
                                             item.get("data_type","uint16"),item.get("byte_order","big"))
                except ValueError:
                    pass  # Isolate invalid values such as a single NaN.
            readings.append(self.edge.reading(row,value,ts))
        if self.current(plan,config):
            box.add_individual(readings)
            if words is not None and self.failures.pop(key,None):
                self.recovered+=1
                if isolated:
                    if all(r["quality"]=="good" for r in readings):
                        self.verified+=1
                    else:
                        self.discarded+=1
            elif isolated and words is None:
                # An exception response must not cause a tight retry loop.
                self.failures[key]=(6,finished+300)
            for row in group:
                period=self.edge.period(row)
                self.edge.due[row["point_id"]]=finished+(min(period,300) if key in self.failures else period)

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
        self.tasks = {}
        self.failures = {}
        self.single = set()
        self.reads = self.merged = self.fallbacks = 0
        self.plan = self.config = None

    def stats(self):
        now = time.monotonic()
        return dict(reads=self.reads, merged=self.merged, fallbacks=self.fallbacks,
                    waiting=sum(until>now for _,until in self.failures.values()))

    def current(self, plan, config):
        return (self.edge.plan is plan and self.edge.config is config
                and time.monotonic() < self.edge.deadline)

    def dispatch(self, box, plan):
        edge = self.edge
        now = time.monotonic()
        if self.plan is not plan or self.config is not edge.config:
            self.plan, self.config = plan, edge.config
            self.failures.clear()
            self.single.clear()
        lanes = defaultdict(lambda:defaultdict(list))
        for row in plan:
            spec, pid = row["edge"], row["point_id"]
            driver = spec["driver"]
            if driver == "mqtt" or now < edge.due.get(pid,0):
                continue
            try:
                if driver == "rtu":
                    bus = edge.config["links"][spec["link"]]
                    if bus["driver"] != "rtu":
                        raise ValueError("Missing serial bus")
                    lane = (driver,bus["path"])
                elif driver == "modbus":
                    lane = (driver,*edge.address(spec))
                elif driver == "bacnet":
                    lane = (driver,)  # BACnet uses one shared application.
                else:
                    continue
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
            if lane[0]=="bacnet":
                for row in rows:
                    if not self.current(plan,config):
                        return
                    try:
                        raw = await edge.bacnet(row["edge"])
                    except Exception:
                        raw = None
                    if self.current(plan,config):
                        edge.due[row["point_id"]] = time.monotonic()+row["seconds"]
                        edge.save(box,row,raw,utc())
                continue
            key = (lane,unit)
            for group,count in blocks(rows):
                if not self.current(plan,config):
                    return
                if self.failures.get(key,(0,0))[1] > time.monotonic():
                    for row in group:
                        edge.save(box,row,None,utc())
                        edge.due[row["point_id"]] = time.monotonic()+row["seconds"]
                    continue
                await self.read(box,plan,config,key,fc,group,count)

    async def read(self, box, plan, config, key, fc, group, count):
        spec = group[0]["edge"]
        mode = (key,fc)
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
                    self.failures[key] = (n,time.monotonic()+min(60,2**n))
                    words = None
                else:
                    if not self.current(plan,config):
                        return
                    self.failures.pop(key,None)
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
            for row in group:
                self.edge.due[row["point_id"]] = finished+row["seconds"]

"""Allowlisted local agent operations. Never interpret a command line from the network."""
from collections import deque
import json
import os
from pathlib import Path
import shutil
import platform
import sys
import time
from uuid import UUID, uuid4


VERSION = "1.10.0"


def os_release():
    kernel = platform.release()
    if platform.system() == "Linux":
        try:
            info = platform.freedesktop_os_release()
            return f"{info['ID']} {info.get('VERSION_ID', '')} · {kernel}"[:96]
        except (OSError, KeyError):
            pass
    return kernel[:96]


def resources():
    cpu = memory = None
    try:
        ticks = list(map(int, Path("/proc/stat").read_text().splitlines()[0].split()[1:9]))
        cpu = sum(ticks), sum(ticks[3:5])
        info = {line.split(":")[0]: int(line.split()[1]) for line in
                Path("/proc/meminfo").read_text().splitlines() if line.startswith(("MemTotal:", "MemAvailable:"))}
        memory = round(100*(1-info["MemAvailable"]/info["MemTotal"]), 1)
    except (OSError, KeyError, ValueError, IndexError, ZeroDivisionError):
        pass
    return cpu, memory


class Agent:
    def __init__(self, folder, gid):
        self.edge = None
        self.file = Path(folder)/("remote-"+gid+".json")
        self.boot = str(uuid4())
        self.started = time.monotonic()
        self.period, self.applied = 60, None
        self.seen = {}
        self.events = deque(maxlen=12)
        self.cpu, _ = resources()
        self.restart_allowed = os.getenv("ALLOW_AGENT_RESTART") == "yes"
        if self.file.exists():
            try:
                saved = json.loads(self.file.read_text())
                if saved["period"] in (10, 30, 60):
                    self.period, self.applied = saved["period"], str(UUID(saved["id"]))
            except (OSError, ValueError, TypeError, KeyError):
                self.log("settings_error")
        self.log("started")

    def log(self, event):
        if not self.events or self.events[-1][1]!=event:
            self.events.append((int(time.time()), event))

    def status(self):
        current, memory = resources()
        cpu = None
        if self.cpu and current and current[0]>self.cpu[0]:
            cpu = round(100*(1-(current[1]-self.cpu[1])/(current[0]-self.cpu[0])), 1)
            cpu = min(100,max(0,cpu))
        if current:
            self.cpu = current
        disk = shutil.disk_usage(self.file.parent)
        return dict(**(self.edge.health() if self.edge else {}),version=VERSION, system=platform.system()[:32], release=os_release(),
                    arch=platform.machine()[:32], boot=self.boot, applied=self.applied, period=self.period,
                    can_restart=self.restart_allowed, cpu=cpu, memory=memory,
                    free=disk.free, total=disk.total, uptime=int(time.monotonic()-self.started),
                    events=list(self.events))

    def apply(self, task):
        if not task:
            return False
        try:
            cid = str(UUID(task["id"]))
            self.seen = {key:end for key,end in self.seen.items() if end>time.time()}
            if (cid in self.seen or cid==self.applied or task["boot"]!=self.boot or
                    not 0 < task["expires"]-time.time() <= 155):
                return False
            action = task["action"]
            if action=="link" and self.edge:
                self.seen[cid]=task["expires"]
                self.edge.link_job=dict(task)
                return False
            if action=="probe" and self.edge:
                self.seen[cid]=task["expires"]
                self.edge.queue_probe(task)
                return False
            if action=="restart" and self.restart_allowed:
                period = self.period
            elif action=="configure" and type(task["period"]) is int and task["period"] in (10,30,60):
                period = task["period"]
            else:
                return False
            old = self.file.read_bytes() if action=="restart" and self.file.exists() else None
            tmp = self.file.with_suffix(".tmp")
            with tmp.open("w") as stream:
                json.dump(dict(id=cid,period=period),stream)
                stream.flush()
                os.fsync(stream.fileno())
            tmp.replace(self.file)
            self.seen[cid] = task["expires"]
            if action=="restart":
                try:
                    os.execv(sys.executable, [sys.executable,*sys.orig_argv[1:]])
                except OSError:
                    if old is None:
                        self.file.unlink()
                    else:
                        tmp.write_bytes(old)
                        tmp.replace(self.file)
                    raise
                return False
            self.applied, self.period = cid, period
            self.log("configured")
            return True
        except (KeyError, TypeError, ValueError, OSError, AttributeError):
            self.log("settings_error")
            return False

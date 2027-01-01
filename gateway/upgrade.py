"""Only install a newer, offline-signed package matching the local platform."""
import base64
import io
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
import time
from uuid import UUID
import zipfile

from gateway.remote import VERSION


def write(path,data):
    temp=path.with_suffix(".tmp")
    temp.write_text(json.dumps(data),encoding="utf8")
    temp.replace(path)


def stage(endpoint, task, agent, key):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    target=task["target"]
    job=str(UUID(task["id"]))
    if (task["boot"]!=agent.boot or not 0<task["expires"]-time.time()<=155
            or not re.fullmatch(r"[0-9]{1,6}(\.[0-9]{1,6}){2}",target)
            or tuple(map(int,target.split(".")))<=tuple(map(int,VERSION.split(".")))):
        return
    code,result=endpoint.post("release?job="+job,"{}")
    if code!=200:
        raise ValueError("release unavailable")
    data=base64.b64decode(result["data"],validate=True)
    signature=base64.b64decode(result["signature"],validate=True)
    system=platform.system()
    public=Ed25519PublicKey.from_public_bytes(base64.b64decode(key,validate=True))
    public.verify(signature,("larix:"+system+":"+target+":").encode()+data)
    root=agent.file.parent.parent
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        folder=Path(tmp)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if (sum(i.file_size for i in z.infolist())>8_000_000 or z.read("target.txt").decode()!=system
                    or any(not re.fullmatch(r"(gateway/)?[a-zA-Z0-9_]+\.[a-z]+",n) for n in z.namelist())):
                raise ValueError("unexpected archive")
            z.extractall(folder)
        subprocess.run([sys.executable,"install.py"],cwd=folder,check=True,timeout=15)
    subprocess.run([sys.executable,"launcher.py","--check",target],cwd=root/target,check=True,timeout=25)
    if task["expires"]>time.time():
        write(root/"pending.json",dict(target=target,id=job))
        raise SystemExit(42)


def confirm(agent):
    job=os.getenv("LARIX_CANDIDATE")
    if job and agent.applied==job:
        write(agent.file.parent.parent/"ready.json",dict(id=job))
        os.environ.pop("LARIX_CANDIDATE",None)

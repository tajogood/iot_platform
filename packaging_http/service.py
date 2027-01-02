"""User-level supervisor. No service is registered by the installer itself."""
import getpass
import json
import os
from pathlib import Path
import platform
import plistlib
import subprocess
import sys
import time

from gateway.remote import VERSION
from gateway.upgrade import write

ROOT=Path.home()/".larix-iot"
PROFILE=ROOT/"site.json"
ACTIVE=ROOT/"active.json"
PENDING=ROOT/"pending.json"
READY=ROOT/"ready.json"


def load(path):
    return json.loads(path.read_text(encoding="utf8"))


def supervise():
    # Hold one per-user lock for the lifetime of the supervisor.
    with (ROOT/"service.lock").open("a+b") as lock:
        run_locked(lock)


def restart_delay(count):
    return (10,30,60,120,300)[min(count,5)-1]


def run_locked(lock):
    lock.seek(0)
    if os.name=="nt":
        import msvcrt
        msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
    else:
        import fcntl
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    error=""
    failures=0
    last_exit=""
    while True:
        current=load(ACTIVE)["version"]
        candidate=load(PENDING) if PENDING.exists() else None
        version=candidate["target"] if candidate else current
        env=dict(os.environ,LARIX_MANAGED="1",LARIX_UPDATE_ERROR=error,
                 LARIX_RESTART_COUNT=str(failures),LARIX_LAST_EXIT=last_exit)
        started=time.monotonic()
        if candidate:
            READY.unlink(missing_ok=True)
            env["LARIX_CANDIDATE"]=candidate["id"]
        try:
            process=subprocess.Popen([sys.executable,"launcher.py","--service"],cwd=ROOT/version,env=env)
        except OSError:
            if not candidate:
                raise
            PENDING.unlink()
            error="신규 버전 실행 실패 · 이전 버전 복귀"
            continue
        try:
            if candidate:
                limit=time.monotonic()+90
                while process.poll() is None and time.monotonic()<limit:
                    if READY.exists() and load(READY)["id"]==candidate["id"]:
                        write(ACTIVE,dict(version=version))
                        PENDING.unlink()
                        error=""
                        break
                    time.sleep(1)
                else:
                    PENDING.unlink()
                    error="신규 버전 연결 실패 · 이전 버전 복귀"
                    continue
            status=process.wait()
            if status!=42:
                if time.monotonic()-started>=600:
                    failures=0
                failures=min(5,failures+1)
                last_exit={75:"collector",76:"sender"}.get(status,"exit")
                time.sleep(restart_delay(failures))
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)


def setup():
    from gateway.http_sender import Endpoint
    import re
    if PROFILE.exists():
        sys.exit("site.json already exists. Stop service and back up the file first.")
    cfg=dict(base=input("HTTPS 서버 주소: ").strip(),gid=input("HTTP 게이트웨이 ID: ").strip(),
             key=getpass.getpass("장비 키: ").strip())
    if not re.fullmatch("[a-z][a-z0-9_-]{1,47}",cfg["gid"]) or cfg["gid"]=="gw-01":
        sys.exit("잘못된 ID")
    if Endpoint(cfg["base"],cfg["gid"],cfg["key"]).post("heartbeat","")[0]!=200:
        sys.exit("서버 연결 또는 인증 실패")
    for field,label in [("modbus","Modbus TCP IP"),("bacnet","BACnet IP"),("mqtt","MQTT TLS 호스트"),
                        ("public_key","OTA Ed25519 공개키 (Base64)")]:
        cfg[field]=input(label+" (미사용 시 Enter): ").strip()
    if cfg["bacnet"]:
        cfg["local"]=input("BACnet 로컬 IPv4: ").strip()
    if cfg["mqtt"]:
        cfg["prefix"]=input("허용 토픽 접두어 [larix/]: ").strip() or "larix/"
        cfg["username"]=input("MQTT 사용자: ").strip()
        if cfg["username"]:
            cfg["password"]=getpass.getpass("MQTT 비밀번호: ")
    write(PROFILE,cfg)
    if not ACTIVE.exists():
        write(ACTIVE,dict(version=VERSION))
    print("설정 완료. service.py run 또는 service.py enable")


def register(enable):
    script=str(Path(__file__).resolve())
    args=[sys.executable,script,"run"]
    if platform.system()=="Linux":
        unit=Path.home()/".config/systemd/user/larix-agent.service"
        unit.parent.mkdir(parents=True,exist_ok=True)
        if enable:
            cmd=" ".join('"'+v.replace("%","%%").replace('"','\\"').replace("$","$$")+'"' for v in args)
            unit.write_text("[Unit]\nDescription=Larix gateway\n[Service]\nExecStart="+cmd+
                            "\nRestart=on-failure\nRestartSec=15\n[Install]\nWantedBy=default.target\n")
        subprocess.run(["systemctl","--user","daemon-reload"],check=True)
        subprocess.run(["systemctl","--user","enable" if enable else "disable","--now",unit.name],check=True)
    elif platform.system()=="Darwin":
        unit=Path.home()/"Library/LaunchAgents/com.larix.gateway.plist"
        unit.parent.mkdir(parents=True,exist_ok=True)
        if enable:
            unit.write_bytes(plistlib.dumps(dict(Label="com.larix.gateway",ProgramArguments=args,RunAtLoad=True,KeepAlive=True)))
        subprocess.run(["launchctl","bootstrap" if enable else "bootout","gui/"+str(os.getuid()),str(unit)],check=True)
        if not enable:
            unit.unlink(missing_ok=True)
    else:
        command=["schtasks","/Create","/SC","ONLOGON","/TR",subprocess.list2cmdline(args)] if enable else ["schtasks","/Delete","/F"]
        subprocess.run(command+["/TN","LarixGateway"],check=True)


if __name__=="__main__":
    os.umask(0o077)
    option=sys.argv[1] if len(sys.argv)==2 else ""
    if option=="setup":
        setup()
    elif option=="run":
        supervise()
    elif option in ("enable","disable"):
        if option=="enable" and not PROFILE.is_file():
            sys.exit("Run setup first")
        register(option=="enable")
    else:
        sys.exit("service.py setup | run | enable | disable")

"""Interactive first connection or unattended CLI with environment credentials."""
import getpass
import os
from pathlib import Path
import re
import sys

from gateway.http_sender import Endpoint, main, run
from gateway.remote import Agent, VERSION
from gateway.outbox import Outbox


def start():
    os.umask(0o077)
    folder = Path(os.environ.setdefault("GATEWAY_STATE", str(Path.home()/".larix-iot"/"state")))
    if sys.argv[1:2] in (["--service"],["--check"]):
        import json
        from gateway.edge import Edge
        root=Path.home()/".larix-iot"
        cfg=json.loads((root/"site.json").read_text(encoding="utf8"))
        if cfg.get("modbus"):
            from pymodbus.client import ModbusTcpClient
        if cfg.get("mqtt"):
            import paho.mqtt.client
        if cfg.get("bacnet"):
            from bacpypes3.app import Application
        if cfg.get("public_key"):
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        if sys.argv[1]=="--check":
            if sys.argv[2]!=VERSION:
                sys.exit("Version mismatch")
            return
        gid=cfg["gid"]
        folder=root/"state"
        folder.mkdir(exist_ok=True)
        agent=Agent(folder,gid)
        if os.getenv("LARIX_CANDIDATE"):
            agent.applied=os.environ["LARIX_CANDIDATE"]
        agent.edge=Edge(folder,gid,cfg)
        box=Outbox(folder/("http-"+gid+".db"),gid)
        try:
            from gateway.local import restore
            agent.edge.db=box.db
            restore(box.db,agent.edge)
            agent.edge.start()
            run(box,Endpoint(cfg["base"],gid,cfg["key"]),agent)
        finally:
            box.db.close()
        return
    if sys.argv[1:]:
        main()
        return
    print("LARIX IoT HTTP ·", VERSION)
    base = input("운영 서버 주소 (https://...): ").strip()
    gid = input("HTTP 게이트웨이 ID: ").strip()
    if not re.fullmatch("[a-z][a-z0-9_-]{1,47}", gid) or gid == "gw-01":
        raise ValueError("등록된 HTTP 게이트웨이 ID를 입력하세요.")
    if not sys.stdin.isatty():
        raise ValueError("터미널에서 실행하세요.")
    key = getpass.getpass("장비 키 (화면에 표시되지 않음): ").strip()
    endpoint = Endpoint(base, gid, key)
    folder.mkdir(parents=True, exist_ok=True)
    box = Outbox(folder/("http-"+gid+".db"), gid)
    try:
        run(box, endpoint, Agent(folder,gid), interactive=True)
    finally:
        box.db.close()


if __name__ == "__main__":
    try:
        start()
    except KeyboardInterrupt:
        pass
    except (ValueError, EOFError, OSError) as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)

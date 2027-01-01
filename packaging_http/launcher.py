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

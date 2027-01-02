"""Local store-and-forward agent for the platform's HTTP gateway API."""
import argparse
import http.client
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

from gateway.remote import Agent
from gateway.outbox import Outbox


class Endpoint:
    def __init__(self, base, gid, key):
        url = urlsplit(base)
        if not url.hostname or url.username or url.password or url.query or url.fragment or not key:
            raise ValueError("서버 주소와 장비 키를 확인하세요")
        if url.scheme == "https":
            self.connection = http.client.HTTPSConnection
        elif url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1", "::1"):
            self.connection = http.client.HTTPConnection
        else:
            raise ValueError("외부 서버는 HTTPS가 필요합니다")
        self.url, self.key = url, key
        self.path = url.path.rstrip("/") + "/api/v1/gateways/" + gid + "/"

    def post(self, action, body):
        # Never forward the device key to a redirect destination.
        conn = self.connection(self.url.hostname, self.url.port, timeout=10)
        try:
            conn.request("POST", self.path+action, body.encode(),
                         {"Content-Type":"application/json", "X-Gateway-Key":self.key})
            response = conn.getresponse()
            if response.status != 200:
                return response.status, None
            obj = json.loads(response.read(2_097_152))
            return 200, obj if isinstance(obj, dict) else {}
        except (OSError, http.client.HTTPException, ValueError):
            return 0, None
        finally:
            conn.close()


def send_one(box, endpoint):
    row = box.next_due()
    if not row:
        return 0.5
    mid, body, attempts = row
    code, reply = endpoint.post("readings", body)
    if code == 200 and reply.get("message_id") == mid:
        box.confirmed(mid)
        return 0
    hold = code in (409, 422)
    box.failed(mid, attempts, "http_"+str(code) if code != 200 else "ack_mismatch", hold)
    if hold:
        print(f"{mid} HTTP {code} · 원본 보류", file=sys.stderr, flush=True)
        return 0
    if code in (401, 403):
        return 30
    return 2


def replay_due(box,endpoint):
    """Keep original message IDs. Fall back to the existing single-message path."""
    rows=box.db.execute("""SELECT id,body,attempts FROM pending
        WHERE due<=? ORDER BY due,rowid LIMIT 20""",(time.time(),)).fetchall()
    if len(rows)<2:
        return send_one(box,endpoint)
    messages=[]
    for mid,body,_ in rows:
        msg=json.loads(body)
        if msg.get("generation") or len(msg["readings"])!=1 or msg["message_id"]!=mid:
            break
        messages.append(msg)
    if len(messages)<2:
        return send_one(box,endpoint)
    code,reply=endpoint.post("replay",json.dumps(dict(messages=messages)))
    if code in (404,405,413,422):
        return send_one(box,endpoint)
    if code!=200:
        return 30 if code in (401,403,429) else 2
    results=reply.get("results")
    if not isinstance(results,dict):
        return 2
    delay=0
    for mid,_,attempts in rows[:len(messages)]:
        status=results.get(mid)
        if status==200:
            box.confirmed(mid)
        elif status in (409,422):
            box.failed(mid,attempts,"http_"+str(status),True)
        else:
            box.failed(mid,attempts,"http_403" if status==403 else "ack_mismatch")
            delay=2
    return delay


def retry_after(code,failures):
    if code in (401,403,422,429):
        return 60
    return min(60,2**min(6,failures))


def run(box, endpoint, agent, interactive=False):
    report_at = 0
    reported_result = None
    failures = missed = 0
    blocked=False
    replay=False
    while True:
        try:
            if agent.edge:
                agent.edge.sent_at=time.monotonic()
            result = (agent.edge.probe_result() or agent.edge.link_result()) if agent.edge else None
            if time.monotonic() >= report_at or (result and result["id"]!=reported_result):
                reported_result = result["id"] if result else None
                if agent.edge:
                    agent.edge.request_at=time.monotonic()
                code, reply = endpoint.post("heartbeat", json.dumps(dict(**box.stats(), remote=agent.status())))
                replay=bool(code==200 and reply.get("replay") and not reply.get("ha") and agent.edge)
                if interactive:
                    if code != 200:
                        raise ValueError({401:"장비 ID와 키를 확인하세요.",403:"수신 중지 또는 접근 제한입니다.",
                                          422:"서버를 먼저 업데이트하세요."}.get(code,"서버 주소와 연결을 확인하세요."))
                    print("연결 확인 · 전송 대기 중 · 종료 Ctrl+C", flush=True)
                    interactive = False
                agent.log("online" if code==200 else "offline")
                task = reply.get("agent_task") if code==200 else None
                if agent.edge:
                    agent.edge.sync(code, reply, endpoint, agent)
                changed = agent.apply(task) if task and task.get("action")!="update" else False
                missed=0 if code==200 else missed+1
                blocked=code in (401,403,429) or (blocked and code!=200)
                interval=retry_after(code,missed) if missed else agent.period
                if agent.edge and (agent.edge.config.get("ha_peer") or agent.edge.ha_role) and code==200:
                    interval=10
                report_at = time.monotonic() + (0 if changed else interval)
            if blocked:
                time.sleep(max(0,report_at-time.monotonic()))
                continue
            delay = replay_due(box,endpoint) if replay else send_one(box, endpoint)
            if delay >= 2:
                failures = min(5, failures+1)
                delay = max(delay, min(60, 2**failures))
            elif not delay:
                failures = 0
            if delay:
                time.sleep(min(delay,max(0,report_at-time.monotonic())))
        except sqlite3.OperationalError:
            print("대기열 저장소를 확인하세요. 재시도합니다.", file=sys.stderr, flush=True)
            time.sleep(2)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("gateway", type=str)
    parser.add_argument("action", choices=["add","run","status","retry","show"])
    parser.add_argument("--id")
    args = parser.parse_args()
    if not re.fullmatch("[a-z][a-z0-9_-]{1,47}", args.gateway):
        parser.error("게이트웨이 ID 형식 오류")
    os.umask(0o077)
    folder = Path(os.getenv("GATEWAY_STATE","state"))
    folder.mkdir(exist_ok=True, parents=True)
    box = Outbox(folder/("http-"+args.gateway+".db"), args.gateway)
    try:
        if args.action == "run":
            run(box, Endpoint(os.environ["IOT_URL"], args.gateway, os.environ["GW_KEY"]), Agent(folder,args.gateway))
        elif args.action == "add":
            readings = json.load(sys.stdin)
            if not isinstance(readings, list) or not all(isinstance(r,dict) for r in readings):
                parser.error("측정값 배열을 입력하세요")
            print(box.add(readings))
        elif args.action == "status":
            print(json.dumps(box.stats()))
            for row in box.db.execute("SELECT id,attempts,reason FROM pending WHERE attempts>0 ORDER BY due LIMIT 50"):
                print(*row)
        elif args.action == "show":
            row = box.db.execute("SELECT body FROM pending WHERE id=?", (args.id,)).fetchone()
            if not row:
                parser.error("대기 중인 메시지 ID를 지정하세요")
            print(row[0])
        else:
            with box.db:
                updated = box.db.execute("UPDATE pending SET due=0 WHERE due IS NULL AND id=?", (args.id,))
                if not updated.rowcount:
                    parser.error("보류 중인 메시지 ID를 지정하세요")
    finally:
        box.db.close()


if __name__ == "__main__":
    main()

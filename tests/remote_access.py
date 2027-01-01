"""Run against an empty, disposable REMOTE_TEST_DATABASE_URL only."""
import json
import os
from pathlib import Path
import re
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from gateway.remote import Agent, VERSION
from server.gateways import inbound, digest
from server.ingest import connect, Receiver
from server.registry import manage
from transport import SITE, GATEWAY, STATUS, CONFIG


def run(folder):
    os.environ.update(DATABASE_URL=os.environ["REMOTE_TEST_DATABASE_URL"],
                      ADMIN_API_KEY=uuid4().hex, ALLOW_AGENT_RESTART="no")
    sql = Path("db/init.sql").read_text()
    with connect() as db:
        if db.execute("SELECT 1 FROM pg_tables WHERE schemaname='public'").fetchone():
            raise RuntimeError("empty test database required")
        for name in ("console_users","push_gateways","push_queue_status","agent_jobs","gateway_status","device_history"):
            db.execute(re.search(r"CREATE TABLE IF NOT EXISTS "+name+r"\s*\(.*?\);",sql,re.S).group())
        for stmt in re.findall(r'ALTER TABLE console_users ADD COLUMN [^;]+;',sql):
            db.execute(stmt)
        db.execute("""INSERT INTO push_gateways(site_id,gateway_id,name,location,token_digest,timeout_s)
                   VALUES (%s,'gw-02','Test','',%s,180)""",(SITE,digest('local')))
    app=FastAPI()
    app.include_router(manage)
    app.include_router(inbound)
    c=TestClient(app)
    headers={'X-Admin-Key':os.environ['ADMIN_API_KEY'],'X-Actor':'qa'}
    path='/api/v1/manage/gateways/gw-02/remote'
    hb='/api/v1/gateways/gw-02/heartbeat'
    agent=Agent(folder,'gw-02')

    def heartbeat():
        body=dict(pending=0,retrying=0,held=0,recovered=0,oldest_s=0,last_ack=None,remote=agent.status())
        response=c.post(hb,json=body,headers={'X-Gateway-Key':'local'})
        assert response.status_code==200,response.text
        return response.json()['agent_task']

    assert c.get(path).status_code==403
    assert c.post(hb,headers={'X-Gateway-Key':'wrong'}).status_code in (401,403)
    assert heartbeat() is None
    health=c.get(path,headers=headers).json()["report"]["health"]
    assert health["version"]==VERSION and health["system"] and health["arch"]
    task=dict(action='configure',period=10,previous=60,boot=agent.boot,reason="test")
    def issue(**changes):
        return c.post(path,headers=headers,json={**task,**changes})
    assert issue(action='restart',period=60).status_code==403
    assert issue().status_code==200
    assert issue().status_code==409
    job=heartbeat()
    assert not agent.apply(dict(job,expires=time.time()-1))
    assert agent.apply(job) and not agent.apply(job)
    assert heartbeat() is None
    def state():
        return c.get(path,headers=headers).json()['jobs'][0]['status']
    assert state()=='applied'
    assert issue().status_code==409
    agent.restart_allowed=True
    heartbeat()
    assert issue(action='restart',previous=10).status_code==200
    job=heartbeat()
    with patch('gateway.remote.os.execv',side_effect=OSError):
        assert not agent.apply(dict(job,id=str(uuid4())))
        assert Agent(folder,'gw-02').applied==agent.applied
    with patch('gateway.remote.os.execv') as restart:
        agent.apply(job)
        restart.assert_called_once()
    assert state()=='pending'
    agent=Agent(folder,'gw-02')
    assert agent.period==10 and heartbeat() is None and state()=='applied'
    print("HTTP and restart confirmation passed")

    path=f'/api/v1/manage/gateways/{GATEWAY}/remote'
    agent=Agent(folder,GATEWAY)
    receiver,client=Receiver(),Mock()
    def report():
        payload=json.dumps(dict(gateway_id=GATEWAY,remote=agent.status())).encode()
        receiver(client,None,SimpleNamespace(topic=STATUS,payload=payload))
    report()
    assert issue(boot=agent.boot).status_code==200
    report()
    topic,payload=client.publish.call_args.args
    assert topic==CONFIG and agent.apply(json.loads(payload)['agent_task'])
    report()
    assert state()=='applied' and client.publish.call_count==1
    receiver.db.close()
    print("MQTT status/config exchange passed")


if __name__=='__main__':
    with tempfile.TemporaryDirectory() as folder:
        run(folder)

"""Run against an empty, disposable REMOTE_TEST_DATABASE_URL only."""
import asyncio
import socketserver
import threading
import json
from gateway.edge import Edge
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
from server import profiles, fleet
from transport import SITE, GATEWAY, STATUS, CONFIG


def run(folder):
    os.environ.update(DATABASE_URL=os.environ["REMOTE_TEST_DATABASE_URL"],
                      ADMIN_API_KEY=uuid4().hex, ALLOW_AGENT_RESTART="no")
    sql = Path("db/init.sql").read_text()
    with connect() as db:
        if db.execute("SELECT 1 FROM pg_tables WHERE schemaname='public'").fetchone():
            raise RuntimeError("empty test database required")
        for name in ("readings","ingest_messages","rule_inbox","quality_jobs","rollup_jobs","device_profiles","profile_devices","points","point_configs","rule_progress","console_users","push_gateways","push_queue_status","agent_jobs","gateway_status","device_history"):
            db.execute(re.search(r"CREATE TABLE IF NOT EXISTS "+name+r"\s*\(.*?\);",sql,re.S).group())
        db.execute(sql[sql.index("CREATE TABLE IF NOT EXISTS alerts ("):sql.index("ALTER TABLE point_configs ADD COLUMN IF NOT EXISTS maintenance_until")])
        db.execute(sql[sql.index("CREATE TABLE IF NOT EXISTS fleet_groups"):])
        db.execute("CREATE TABLE tenant_points(site_id text,point_id text,customer_id int)")
        db.execute("ALTER TABLE agent_jobs ADD COLUMN IF NOT EXISTS target text")
        db.execute("ALTER TABLE agent_jobs ADD COLUMN IF NOT EXISTS diagnostic jsonb")
        for stmt in re.findall(r'ALTER TABLE console_users ADD COLUMN [^;]+;',sql):
            db.execute(stmt)
        db.execute("""INSERT INTO push_gateways(site_id,gateway_id,name,location,token_digest,timeout_s)
                   VALUES (%s,'gw-02','Test','',%s,180)""",(SITE,digest('local')))
    from server import monitor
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
    spec=dict(name="Probe",point_id="site.a.b.temp",source="push",gateway_id="gw-02",
              unit="degC",address=0,edge=dict(driver="modbus",channel=17))
    res=c.post("/api/v1/manage/sensors",json=spec,headers=headers)
    assert res.status_code==200 and res.json()["state"]=="testing",res.text
    def inputs(links=None,rtu=False,typed=False):
        body=dict(pending=0,retrying=0,held=0,recovered=0,oldest_s=0,last_ack=None,
                  remote=dict(agent.status(),integrated=True,links=links,rtu=rtu,typed_modbus=typed))
        return c.post(hb,json=body,headers={"X-Gateway-Key":"local"}).json()["inputs"]
    assert inputs()[0]["edge"]["channel"]==17
    second=dict(spec,name="Second",point_id="site.a.c.temp",edge=dict(spec["edge"],link="meter-b"))
    def register():
        return c.post("/api/v1/manage/sensors",json=second,headers=headers)
    assert register().status_code==422
    inputs({"meter-b":"bacnet"})
    assert register().status_code==422
    inputs({"meter-b":"modbus"})
    assert register().status_code==200
    assert [r["edge"]["link"] for r in inputs({"meter-b":"modbus"})]==["","meter-b"]
    assert len(inputs())==1
    buses={"line1":"rtu","meter-b":"modbus"}
    inputs(buses,True)
    second=dict(spec,name="Serial",point_id="site.a.d.temp",edge=dict(driver="rtu",link="line1",device=7,channel=0,function=3))
    for bad in (dict(link=""),dict(link="meter-b"),dict(device=0),dict(device=248),dict(function=6)):
        assert c.post("/api/v1/manage/sensors",headers=headers,json=dict(second,edge=dict(second["edge"],**bad))).status_code==422
    assert register().status_code==200
    assert inputs(buses,True)[2]["edge"]["function"]==3
    assert len(inputs({"meter-b":"modbus"}))==2
    assert len(inputs())==1
    inputs(buses,True)
    base="/api/v1/manage/sensors/profiles"
    def post(path,body,status=200):
        res=c.post(base+path,headers=headers,json=body)
        assert res.status_code==status,res.text
        return res.json()
    profile=dict(manufacturer="Example",model="TH",protocol="edge-rtu",interval_s=30,
                 metrics=[dict(code="temp",label="Temp",register=17,function=3,unit="degC",conversion=dict(factor=0.1)),
                          dict(code="rh",label="Humidity",register=65535,unit="%")])
    assert post("/preview",dict(profile=profile,sample='{"17":235,"65535":60}'))[0]["value"]==23.5
    post("/preview",dict(profile=profile,sample='{"17":-1,"65535":60}'),422)
    saved=post("",profile)
    assert c.get(base,headers=headers).json()["gateways"][0]["links"]==buses
    path_id="/"+str(saved["id"])
    row=dict(gateway_id="gw-02",link="line1",device=8,name="Room",prefix="site.b.c")
    post(path_id+"/deploy",dict(row,link="meter-b",revision=1),422)
    group=dict(revision=1,testing=True,items=[row,dict(row,name="Other",prefix="site.b.d")])
    assert post(path_id+"/batch",dict(group,commit=True))["errors"]
    group["items"][1]["device"]=9
    assert post(path_id+"/batch",group)["count"]==4
    assert post(path_id+"/batch",dict(group,commit=True))["registered"]
    mapped={r["point_id"]:r["edge"] for r in inputs(buses,True)}
    assert mapped["site.b.c.temp"]["multiplier"]==0.1 and mapped["site.b.d.rh"]["device"]==9
    assert mapped["site.b.c.temp"]["function"]==3 and mapped["site.b.d.rh"]["channel"]==65535
    tcp=dict(profile,protocol="edge-modbus",model="TCP")
    post("",tcp,422)
    tcp["metrics"]=[dict(profile["metrics"][0],function=4)]
    tid=post("",tcp)["id"]
    post(f"/{tid}/deploy",dict(row,revision=1,prefix="site.c.e",name="Tcp",link="meter-b",testing=True))
    assert any(r["point_id"]=="site.c.e.temp" and r["edge"]["link"]=="meter-b" for r in inputs(buses,True))
    signed=dict(profile["metrics"][0],data_type="int16")
    power=dict(profile["metrics"][1],register=18,data_type="float32",byte_order="word")
    industrial=dict(profile,model="Mixed",metrics=[signed,power])
    sample=dict(profile=industrial,sample='{"17":65511,"18":0,"19":16828}')
    assert [x["value"] for x in post("/preview",sample)]==[-2.5,23.5]
    post("/preview",dict(sample,sample='{"17":0,"18":1}'),422)
    post("",dict(industrial,metrics=[dict(power,register=65535)]),422)
    post("",dict(industrial,metrics=[power,dict(signed,register=19)]),422)
    pid=post("",industrial)["id"]
    device=dict(row,revision=1,prefix="site.t.x",device=11,name="Mixed",testing=True)
    post(f"/{pid}/deploy",device,422)
    inputs(buses,True,True)
    post(f"/{pid}/deploy",device)
    assert not any(r["point_id"].startswith("site.t.") for r in inputs(buses,True))
    assert [r["edge"]["data_type"] for r in inputs(buses,True,True) if r["point_id"].startswith("site.t.")]==["float32","int16"]
    print("Typed preview, overlap, rollout and rollback isolation passed")
    print("Modbus TCP/RTU profile preview, deployment and batch validation passed")
    print("RTU validation and driver filtering passed")
    print("Gateway link registration and legacy filtering passed")
    def remote():
        return c.get(path,headers=headers).json()
    def request_probe(**changes):
        job=dict(action="probe",period=agent.period,previous=agent.period,boot=agent.boot,
                 reason="field check",point_id=spec["point_id"],revision=1)
        return c.post(path,headers=headers,json={**job,**changes})
    assert request_probe().status_code==409
    requests=[]
    class Meter(socketserver.StreamRequestHandler):
        def handle(self):
            req=self.rfile.read(12)
            requests.append(req[6:])
            self.wfile.write(req[:4]+bytes([0,5,1,4,2,0,235]))
    with socketserver.TCPServer(("127.0.0.1",0),Meter) as device:
        edge=agent.edge=Edge(folder,"gw-02",dict(modbus="127.0.0.1",modbus_port=device.server_address[1]))
        def exchange():
            payload=dict(pending=0,retrying=0,held=0,recovered=0,oldest_s=0,last_ack=None,remote=agent.status())
            res=c.post(hb,json=payload,headers={"X-Gateway-Key":"local"})
            assert res.status_code==200,res.text
            edge.sync(200,res.json(),None,agent)
            agent.apply(res.json()["agent_task"])
            return res.json()["agent_task"]
        exchange()
        candidate=next(s for s in remote()["sensors"] if s["point_id"]==spec["point_id"])
        revision=candidate["revision"]
        assert request_probe(point_id="other.gw.temp.a").status_code==409
        assert request_probe(revision=revision+1).status_code==409
        assert request_probe(revision=revision).status_code==200
        assert request_probe(revision=revision).status_code==409
        probe=exchange()
        assert probe["action"]=="probe" and exchange()==probe
        edge.poller.plan=edge.plan  # existing synchronized schedule between two normal reads
        edge.due={r["point_id"]:time.monotonic()+600 for r in edge.plan}
        box=Mock()
        thread=threading.Thread(target=device.handle_request,daemon=True)
        thread.start()
        asyncio.run(edge.cycle(box))
        thread.join(2)
        assert requests==[bytes([1,4,0,17,0,1])]
        assert not box.mock_calls
        assert exchange() is None
        job=remote()["jobs"][0]
        assert job["status"]=="applied" and job["diagnostic"]["result"]["words"]==[235]
        assert job["diagnostic"]["result"]["value"]==235 and not edge.probe
        assert request_probe(revision=revision).status_code==200
        exchange()
        edge.read_words=Mock(side_effect=TimeoutError("private host"))
        asyncio.run(edge.cycle(box))
        exchange()
        job=remote()["jobs"][0]
        assert job["status"]=="failed" and job["diagnostic"]["result"]["code"]=="timeout"
        assert "private host" not in str(job)
        assert request_probe(revision=revision).status_code==200
        with connect() as db:
            db.execute("UPDATE points SET revision=revision+1 WHERE point_id=%s",(spec["point_id"],))
        assert exchange() is None and remote()["jobs"][0]["status"]=="cancelled"
        new_rev=next(s["revision"] for s in remote()["sensors"] if s["point_id"]==spec["point_id"])
        assert request_probe(revision=new_rev).status_code==200
        with connect() as db:
            db.execute("UPDATE agent_jobs SET expires=clock_timestamp()-interval '1 second' WHERE status='pending'")
        assert exchange() is None and remote()["jobs"][0]["status"]=="expired"
        from gateway import local
        from gateway.outbox import Outbox
        def change(target,rev):
            return c.post(path,headers=headers,json=dict(action="link",reason="switch",
                period=agent.period,previous=agent.period,boot=agent.boot,
                change=dict(link="",revision=rev,after=target)))
        rev="a"*24
        old="127.0.0.1:502"
        target="127.0.0.1:"+str(device.server_address[1])
        assert change(target,rev).status_code==409
        edge.folder=Path(folder)/"state"
        edge.folder.mkdir(exist_ok=True)
        edge.config=dict(modbus="127.0.0.1",modbus_port=502,local_revision=rev,
                         allow_link_changes=True,approved_tcp={"":[old,target]},password="keep-local")
        profile_file=Path(folder)/"site.json"
        profile_file.write_text(json.dumps(edge.config))
        box=Outbox(edge.folder/"settings.db","gw-02")
        with box.db:
            local.put(box.db,"revision",rev)
        del edge.read_words
        exchange()
        assert "keep-local" not in str(remote())
        assert change("127.0.0.1:9999",rev).status_code==409
        assert change(target,"b"*24).status_code==409
        assert change(target,rev).status_code==200
        task=exchange()
        assert task["action"]=="link" and exchange()==task
        thread=threading.Thread(target=device.handle_request,daemon=True)
        thread.start()
        asyncio.run(edge.cycle(box))
        thread.join(3)
        assert edge.link_result()["code"]=="ok",edge.link_result()
        assert edge.config==json.loads(profile_file.read_text()) and edge.config["modbus_port"]==device.server_address[1]
        assert exchange() is None and remote()["jobs"][0]["status"]=="applied"
        rev=edge.config["local_revision"]
        assert change(old,rev).status_code==200
        exchange()
        edge.due={r["point_id"]:time.monotonic()+600 for r in edge.plan}
        edge.read_words=Mock(side_effect=TimeoutError())
        asyncio.run(edge.cycle(box))
        assert exchange() is None and remote()["jobs"][0]["status"]=="failed"
        assert json.loads(profile_file.read_text())==edge.config and edge.config["local_revision"]==rev
        assert change(old,rev).status_code==200
        exchange()
        edge.read_words=Mock(return_value=[25])
        asyncio.run(edge.cycle(box))
        assert exchange() is None and remote()["jobs"][0]["status"]=="applied"
        assert edge.config["modbus_port"]==502
        box.db.close()
        print("Remote link TCP preflight, stale revision, allowlist, timeout and restore passed")
        agent.edge=None
    print("Remote probe TCP read, duplicate delivery, timeout and revision guard passed")
    with connect() as db:
        db.execute("UPDATE points SET state='maintenance'")
    assert inputs()==[]
    print("Registration and automatic plan removal passed")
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
    os.environ["AGENT_RELEASE_DIR"]=folder
    archive=Path(folder)/("Linux-"+VERSION+".zip")
    archive.write_bytes(b"qa")
    archive.with_suffix(".sig").write_text("qa")
    def update_report(version):
        body=dict(pending=0,retrying=0,held=0,recovered=0,oldest_s=0,last_ack=None,
                  remote=dict(agent.status(),integrated=True,ota=True,system="Linux",version=version))
        return c.post(hb,json=body,headers={"X-Gateway-Key":"local"}).json()["agent_task"]
    update_report("1.0.0")
    assert issue(action="update",target=VERSION,previous=10,boot=agent.boot).status_code==200
    task_id=update_report("1.0.0")["id"]
    url="/api/v1/gateways/gw-02/release?job="+task_id
    assert c.post(url,headers={"X-Gateway-Key":"local"}).status_code==200
    agent.boot=str(uuid4())
    agent.applied=task_id
    update_report("1.0.0")
    assert state()=="pending"
    update_report(VERSION)
    assert state()=="applied"
    assert c.post(url,headers={"X-Gateway-Key":"local"}).status_code==409
    print("OTA delivery and target confirmation passed")
    base="/api/v1/manage/gateways/fleet"
    def post(suffix,body,status=200):
        res=c.post(base+suffix,headers=headers,json=body)
        assert res.status_code==status,res.text
        return res.json()
    def latest():
        return c.get(base,headers=headers).json()["runs"][0]
    with connect() as db:
        db.execute("""INSERT INTO push_gateways(site_id,gateway_id,name,location,token_digest,timeout_s)
                   VALUES (%s,'gw-03','Third','',%s,180)""",(SITE,digest("third")))
    group=dict(name="North",members=["gw-02","gw-03"],revision=0)
    assert c.get(base).status_code==403
    post("/groups",dict(group,members=["gw-02","gw-02"]),422)
    post("/groups",group)
    post("/groups",group,409)
    start=dict(name="North",revision=1,action="configure",target="30",reason="batch")
    post("/runs",dict(start,revision=2),409)
    rid=post("/runs",start)["id"]
    post("/runs",start,409)
    def control(op):
        return post("/runs/"+rid,dict(op=op,reason="qa"))
    fleet.advance()
    fleet.advance()
    assert [i["status"] for i in latest()["items"]]==["pending","queued"]
    control("pause")
    assert agent.apply(heartbeat())
    heartbeat()
    fleet.advance()
    assert latest()["state"]=="paused" and latest()["items"][1]["status"]=="queued"
    control("resume")
    fleet.advance()
    fleet.advance()
    assert [i["status"] for i in latest()["items"]]==["applied","failed"]
    third=Agent(folder,"gw-03")
    def report_third():
        body=dict(pending=0,retrying=0,held=0,recovered=0,oldest_s=0,last_ack=None,remote=third.status())
        return c.post(hb.replace("gw-02","gw-03"),json=body,headers={"X-Gateway-Key":"third"}).json()["agent_task"]
    report_third()
    control("retry")
    fleet.advance()
    assert [i["gid"] for i in latest()["items"]]==["gw-03"]
    assert third.apply(report_third())
    report_third()
    fleet.advance()
    assert latest()["items"][0]["status"]=="applied"
    rid=post("/runs",start)["id"]
    fleet.advance()
    assert latest()["items"][0]["status"]=="skipped"
    control("stop")
    fleet.advance()
    assert latest()["items"][1]["status"]=="cancelled"
    update_report("1.0.0")
    rid=post("/runs",dict(start,action="update",target=VERSION))["id"]
    fleet.advance()
    assert update_report("1.0.0")["target"]==VERSION
    with connect() as db:
        db.execute("UPDATE agent_jobs SET expires=clock_timestamp() WHERE status='pending'")
    fleet.advance()
    assert latest()["state"]=="paused" and latest()["items"][0]["status"]=="failed"
    control("stop")
    fleet.advance()
    print("Fleet sequential delivery, pause/resume, scoped retry, skip, stop and OTA timeout passed")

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
    from server.rules import agent_watchdog
    from server.alerts import dispatch
    from datetime import datetime, timezone, timedelta
    agent=Agent(folder,"gw-02")
    agent.edge=Edge(Path(folder),"gw-02",{})
    agent.edge.restarts=3
    agent.edge.poller.failures[("bus",1)]=(6,time.monotonic()+300)
    heartbeat()
    now=datetime.now(timezone.utc)
    with connect() as db:
        agent_watchdog(db,now)
        agent_watchdog(db,now)
        rows=db.execute("SELECT code FROM alerts WHERE target='gw-02'").fetchall()
        assert sorted(r["code"] for r in rows)==["agent_modbus","agent_restart"]
        db.execute("UPDATE push_queue_status SET received_at=received_at-interval '200 seconds' WHERE gateway_id='gw-02'")
        assert "gw-02" in agent_watchdog(db,now)
        assert len(db.execute("SELECT 1 FROM alerts WHERE recovered_at IS NULL").fetchall())==3
    incidents="/api/v1/manage/gateways/gw-02/incidents"
    assert c.get(incidents).status_code==403
    assert c.get(incidents+"?days=2",headers=headers).status_code==422
    assert c.get(incidents,headers=headers).json()["summary"]["ongoing"]==3
    agent.edge.restarts=0
    agent.edge.link_failures=2
    agent.edge.poller.verified=1
    agent.edge.poller.failures.clear()
    heartbeat()
    with connect() as db:
        agent_watchdog(db,datetime.now(timezone.utc))
        assert not db.execute("SELECT 1 FROM alerts WHERE recovered_at IS NULL").fetchone()
        send=Mock()
        while dispatch(db,now+timedelta(hours=1),send):
            pass
        assert not send.called
        assert len(db.execute("SELECT 1 FROM notification_jobs WHERE status='cancelled'").fetchall())==6
    print("Gateway outage, restart and Modbus alert deduplication, recovery and notification cancellation passed")
    history=c.get(incidents,headers=headers).json()
    assert history["summary"]["automatic"]==2 and history["summary"]["ongoing"]==0,history
    assert history["summary"]["mean_s"] is not None
    assert {i["code"] for i in history["items"] if i["outcome"]=="automatic"}=={"agent_offline","agent_modbus"}
    agent.edge.link_failures=0
    agent.edge.poller.failures[("bus",1)]=(6,time.monotonic()+300)
    heartbeat()
    with connect() as db:
        agent_watchdog(db,datetime.now(timezone.utc))
    agent.edge.poller.failures.clear()
    agent.edge.poller.discarded+=1
    heartbeat()
    with connect() as db:
        agent_watchdog(db,datetime.now(timezone.utc))
    history=c.get(incidents,headers=headers).json()
    assert history["items"][0]["occurrences"]==2 and history["items"][0]["outcome"]=="cleared",history
    assert history["summary"]["automatic"]==2
    from server.rules import resolution
    detail=dict(baseline=dict(boot="first",verified=0,discarded=0),isolated=1)
    assert resolution("agent_modbus",detail,"next",dict(verified=1,discarded=0),None)["kind"]=="cleared"
    assert resolution("agent_offline",detail,"first",dict(retry_count=1),"중지")["kind"]=="excluded"
    print("Incident recurrence, automatic verification and configuration reset passed")
    ha_flow(c,headers,Path(folder))
    asyncio.run(ua_flow(c,headers,Path(folder)))
    commission_flow(c,headers,Path(folder))


def commission_flow(c,headers,folder):
    from gateway.outbox import utc
    agent=Agent(folder,"gw-02")
    agent.edge=Edge(folder,"gw-02",dict(links=dict(meter=dict(driver="modbus"),air=dict(driver="bacnet"),
                                                   bus=dict(driver="rtu"))))
    url="/api/v1/manage/gateways/gw-02/commission"
    def send(action,body):
        res=c.post("/api/v1/gateways/gw-02/"+action,headers={"X-Gateway-Key":"local"},json=body)
        assert res.status_code==200,res.text
        return res.json()
    def beat():
        return send("heartbeat",dict(pending=0,retrying=0,held=0,recovered=0,oldest_s=0,last_ack=None,remote=agent.status()))
    assert c.get(url).status_code==403
    assert c.get(url,headers=headers).status_code==409
    beat()
    info=c.get(url,headers=headers).json()
    assert info["links"]==dict(meter="modbus",air="bacnet",bus="rtu"),info
    def register(key,expected,boot=agent.boot,**edge):
        spec=dict(point_id="qa.lab.line."+key,name="wizard "+key,source="push",unit="count",
                  gateway_id="gw-02",address=0,edge=edge)
        res=c.post(url,headers=headers,json=dict(boot=boot,sensor=spec))
        assert res.status_code==expected,res.text
        if expected==200:
            assert res.json()["state"]=="testing"
    register("bad",409,driver="modbus",link="air")
    register("reboot",409,str(uuid4()),driver="modbus",link="meter")
    register("power",200,driver="modbus",link="meter",channel=10,data_type="float32")
    register("overlap",409,driver="modbus",link="meter",channel=11)
    register("rtu",200,driver="rtu",link="bus",channel=11,device=2,function=3)
    register("air",200,driver="bacnet",link="air",channel=11)
    register("duplicate",409,driver="bacnet",link="air",channel=11,device=5)
    assert len([r for r in beat()["inputs"] if r["point_id"].startswith("qa.lab.line.")])==3
    send("readings",dict(message_id=str(uuid4()),readings=[
        dict(point_id="qa.lab.line.power",value=0,quality="good",ts=utc()),
        dict(point_id="qa.lab.line.air",value=None,quality="comm_error",ts=utc())]))
    points={p["point_id"]:p for p in c.get(url,headers=headers).json()["points"]}
    assert points["qa.lab.line.power"]["recent"] and points["qa.lab.line.power"]["value"]==0
    assert points["qa.lab.line.air"]["quality"]=="comm_error"
    from gateway.http_sender import replay_due
    from gateway.outbox import Outbox
    box=Outbox(folder/"replay.db","gw-02")
    try:
        ids=[box.add([dict(point_id="qa.lab.line.rtu",value=n,quality="good",ts=utc())]) for n in range(3)]
        class Platform:
            def post(self,path,raw):
                assert path=="replay"
                payload=json.loads(raw)
                assert c.post("/api/v1/gateways/gw-02/replay",json=payload).status_code==401
                return 200,send(path,payload)
        platform=Platform()
        platform_real=platform.post
        with patch.object(platform,"post",side_effect=lambda path,raw:(platform_real(path,raw) and (0,None))):
            assert replay_due(box,platform)==2
        assert box.count()==3
        assert replay_due(box,platform)==0 and box.count()==0
        with connect() as db:
            assert db.execute("SELECT count(*) AS n FROM readings WHERE point_id='qa.lab.line.rtu'").fetchone()["n"]==3
        for i in range(2):
            box.add([dict(point_id="qa.lab.line.rtu",value=i,quality="good",ts=utc() if i else "2020-01-01T00:00:00Z")])
        assert replay_due(box,platform)==0 and box.stats()["held"]==1 and box.count()==1
        print("Replay lost ACK, duplicate protection, per-message hold and authentication passed")
    finally:
        box.db.close()

    with connect() as db:
        db.execute("UPDATE push_queue_status SET received_at=received_at-interval '200 seconds'")
    register("late",409,driver="modbus",link="meter",channel=90)
    print("Commissioning, freshness, address overlap, plan delivery and first reading passed")
    with connect() as db:
        sql=Path("db/init.sql").read_text()
        db.execute(re.search(r"CREATE TABLE IF NOT EXISTS live_quality_limits\s*\(.*?\);",sql,re.S).group())
        db.execute("UPDATE points SET state='operating' WHERE point_id='qa.lab.line.power'")
    url="/api/v1/manage/sensors/live-quality"
    assert c.get(url).status_code==403
    report=c.get(url,headers=headers).json()
    power=next(p for p in report["points"] if p["point_id"]=="qa.lab.line.power")
    assert power["link"]=="meter" and power["driver"]=="modbus"
    assert power["samples"][0]["received_at"] and power["samples"][0]["value"]==0
    assert report["gateways"]["gw-02"]["pending"]==0
    print("Live quality transport timestamps, device mapping and queue status passed")


async def ua_flow(c,headers,folder):
    from asyncua import Server
    from gateway.outbox import Outbox
    import socket
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        endpoint=f"opc.tcp://127.0.0.1:{sock.getsockname()[1]}/plc/"
    server=Server()
    await server.init()
    server.set_endpoint(endpoint)
    idx=await server.register_namespace("urn:larix:qa")
    obj=await server.nodes.objects.add_object(idx,"Pump")
    await obj.add_variable(idx,"Temperature",21.5)
    await obj.add_variable(idx,"Running",False)
    await obj.add_variable(idx,"Ignored","text")
    box=Outbox(folder/"ua.db","gw-02")
    agent=Agent(folder,"gw-02")
    edge=agent.edge=Edge(folder,"gw-02",dict(gid="gw-02",ua_url=endpoint))
    api="/api/v1/manage/gateways/gw-02/opcua"
    def send(action,body):
        res=c.post("/api/v1/gateways/gw-02/"+action,headers={"X-Gateway-Key":"local"},json=body)
        assert res.status_code==200,res.text
        return res.json()
    def beat():
        status=agent.status()
        assert endpoint not in json.dumps(status)
        edge.sync(200,send("heartbeat",dict(pending=0,retrying=0,held=0,recovered=0,
                oldest_s=0,last_ack=None,remote=status)),None,agent)
    def register(sensors,expected):
        res=c.post(api,headers=headers,json=dict(sensors=sensors))
        assert res.status_code==expected,res.text
    with connect() as db:
        db.execute("UPDATE points SET state='disabled'")
    async with server:
        await edge.cycle(box)
        beat()
        assert c.get(api).status_code==403
        catalog=c.get(api,headers=headers).json()
        assert catalog["state"]=="ready",catalog
        tags={t["kind"]:t["key"] for t in catalog["tags"]}
        assert set(tags)=={"Double","Boolean"},catalog
        temp=dict(point_id="qa.ua.pump.temp",name="Pump Temp",source="push",unit="degC",
                  gateway_id="gw-02",address=0,edge=dict(driver="opcua",ua_tag=tags["Double"]))
        run=dict(temp,point_id="qa.ua.pump.run",name="Pump Run",unit="bool",
                 edge=dict(driver="opcua",ua_tag=tags["Boolean"]))
        register([temp,dict(run,edge=dict(driver="opcua",ua_tag="0"*64))],409)
        register([temp,dict(run,unit="count")],422)
        assert not c.get(api,headers=headers).json()["linked"]
        register([temp,run],200)
        register([dict(temp,point_id="qa.ua.pump.other",name="other")],409)
        beat()
        await edge.cycle(box)
        got={}
        for _ in range(2):
            mid,raw,_=box.next_due()
            payload=json.loads(raw)
            sample=payload["readings"][0]
            got[sample["point_id"]]=sample["value"]
            send("readings",payload)
            box.confirmed(mid)
        assert got=={temp["point_id"]:21.5,run["point_id"]:0},got
        with connect() as db:
            assert db.execute("SELECT count(*) AS n FROM readings WHERE point_id LIKE 'qa.ua.%'").fetchone()["n"]==2
            db.execute("UPDATE push_queue_status SET received_at=received_at-interval '200 seconds'")
        assert c.get(api,headers=headers).json()["state"]=="stale"
    box.db.close()
    print("OPC UA browse, atomic registration, polling and receipt passed")


def ha_flow(c,headers,folder):
    from gateway.outbox import Outbox,utc
    from gateway import local
    from concurrent.futures import ThreadPoolExecutor
    url="/api/v1/manage/gateways/ha"
    a,b="gw-02","gw-03"
    keys={a:"local",b:"third"}
    def post(gid,op,body):
        return c.post(f"/api/v1/gateways/{gid}/{op}",headers={"X-Gateway-Key":keys[gid]},json=body)
    agents={g:Agent(folder,g) for g in keys}
    for gid in keys:
        agents[gid].edge=Edge(folder,gid,dict(gid=gid,modbus="127.0.0.1",ha_peer=b if gid==a else a))
    def beat(gid,pending=0):
        agent=agents[gid]
        response=post(gid,"heartbeat",dict(pending=pending,retrying=0,held=0,recovered=0,
                oldest_s=0,last_ack=None,remote=agent.status()))
        assert response.status_code==200,response.text
        agent.edge.sync(200,response.json(),None,agent)
        return response.json()
    def manage(op,generation=None,status=200):
        res=c.post(url,headers=headers,json=dict(main_id=a,spare_id=b,reason="QA",op=op,generation=generation))
        assert res.status_code==status,res.text
    def pair():
        return c.get(url,headers=headers).json()["pairs"][0]
    def expire():
        with connect() as db:
            db.execute("UPDATE gateway_pairs SET expires=clock_timestamp()-interval '1 second'")
    def batch(gid):
        edge=agents[gid].edge
        box=Outbox(folder/(gid+"ha.db"),gid)
        try:
            box.add([edge.reading(edge.plan[0],21,utc())])
            _,raw,_=box.next_due()
            return json.loads(raw)
        finally:
            box.db.close()
    assert c.get(url).status_code==403
    with connect() as db:
        db.execute("UPDATE points SET state='testing' WHERE point_id='site.a.b.temp'")
    manage("create",status=409)
    beat(a)
    beat(b,1)
    manage("create",status=409)
    beat(b)
    manage("create")
    manage("create",status=409)
    first=beat(a)
    assert first["ha"]["role"]=="active" and first["inputs"]
    from server.rules import agent_watchdog
    from datetime import datetime,timezone
    assert pair()["check"]==dict(sensors=1,target=b,issues=[])
    agents[b].edge.config["modbus"]=""
    beat(b)
    assert "기본 장비" in pair()["check"]["issues"][0]
    manage("switch",pair()["generation"],409)
    with connect() as db:
        for _ in range(2):
            agent_watchdog(db,datetime.now(timezone.utc))
        assert db.execute("SELECT count(*) n FROM alerts WHERE code='agent_ha' AND recovered_at IS NULL").fetchone()["n"]==1
    agents[b].edge.config["modbus"]="127.0.0.1"
    beat(b)
    with connect() as db:
        agent_watchdog(db,datetime.now(timezone.utc))
        assert not db.execute("SELECT 1 FROM alerts WHERE code='agent_ha' AND recovered_at IS NULL").fetchone()
    assert not pair()["first_good_at"]
    assert not beat(b)["inputs"]
    old=first["ha"]["generation"]
    boot=agents[a].boot
    agents[a].boot=str(uuid4())
    assert not beat(a)["inputs"]
    agents[a].boot=boot
    assert beat(a)["ha"]["generation"]==old
    payload=batch(a)
    assert payload["generation"]==old and "_generation" not in payload["readings"][0]
    assert post(a,"readings",payload).status_code==200
    assert post(a,"readings",payload).status_code==200
    assert pair()["first_good_point"]=="site.a.b.temp"
    assert post(a,"readings",dict(payload,generation=None)).status_code==409
    assert post(b,"readings",dict(payload,gateway_id=b)).status_code==409
    with connect() as db:
        assert db.execute("SELECT count(*) n FROM readings").fetchone()["n"]==1
    box=Outbox(folder/"cached-ha.db",a)
    local.heartbeat(box.db,agents[a].edge,200)
    restart=Edge(folder,a,agents[a].edge.config)
    local.restore(box.db,restart)
    assert restart.plan==[]
    box.db.close()
    expire()
    assert post(a,"readings",payload).status_code==409
    second=beat(b)
    assert second["inputs"]==first["inputs"] and second["ha"]["generation"]!=old
    assert not pair()["first_good_at"]
    error=batch(b)
    error["readings"][0].update(quality="comm_error",value=None)
    assert post(b,"readings",error).status_code==200
    assert not pair()["first_good_point"]
    # Drop the synthetic queue row only after its successful acknowledgement.
    box=Outbox(folder/(b+"ha.db"),b)
    box.confirmed(error["message_id"])
    box.db.close()
    assert post(b,"readings",batch(b)).status_code==200
    assert pair()["first_good_at"] and pair()["check"]["target"]==a
    print("HA missing link, guarded switch, alert recovery and generation-specific first reading passed")
    assert not beat(a)["inputs"]
    manage("remove",old,409)
    current=pair()
    assert current["holder"]==b and current["switches"]==1
    manage("remove",current["generation"],409)
    manage("switch",current["generation"])
    assert beat(b)["ha"]["role"]=="draining"
    assert not beat(a)["inputs"]
    expire()
    assert beat(a)["ha"]["role"]=="active"
    assert post(a,"readings",payload).status_code==409
    expire()
    with ThreadPoolExecutor(2) as pool:
        winners=list(pool.map(beat,(a,b)))
    assert sum(bool(row["inputs"]) for row in winners)==1
    expire()
    manage("remove",pair()["generation"])
    assert "ha" not in beat(a)
    assert post(a,"readings",payload).status_code==409
    print("HA fencing, durable generation, concurrent takeover, manual return and removal passed")


if __name__=='__main__':
    with tempfile.TemporaryDirectory() as folder:
        run(folder)

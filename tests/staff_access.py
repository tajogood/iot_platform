"""Integration check for an empty disposable PostgreSQL database only.
STAFF_TEST_DATABASE_URL must point at a dedicated empty test database.
Run: python -m tests.staff_access or PYTHONPATH=. python tests/staff_access.py
"""
import os
import re
import uuid
from pathlib import Path
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb
from server import ops
from server.ingest import connect
from server.registry import manage
from server.staff import staff
from transport import SITE


def run():
    os.environ.update(DATABASE_URL=os.environ["STAFF_TEST_DATABASE_URL"],
                      CONSOLE_LOGIN="yes",ADMIN_API_KEY=uuid.uuid4().hex)
    sql=Path("db/init.sql").read_text()
    output=dict(name="Fan",kind="fan",channel="fan1")
    with connect() as db:
        if db.execute("SELECT 1 FROM pg_tables WHERE schemaname=current_schema()").fetchone():
            raise RuntimeError("Requires an empty temporary database")
        for table in ["console_users","inventory_nodes","inventory_assignments","device_history",
                      "points","push_gateways","readings","control_commands","output_rules"]:
            db.execute(re.search(r"CREATE TABLE IF NOT EXISTS "+table+r"\s*\(.*?\);",sql,re.S).group())
        for change in re.findall(r"ALTER TABLE (?:console_users|inventory_assignments|push_gateways) ADD COLUMN [^;]+;",sql):
            db.execute(change)
        for depth,parent,name in [(1,None,'C'),(2,1,'A'),(2,1,'B'),(3,2,'Z1'),(3,3,'Z2')]:
            db.execute("INSERT INTO inventory_nodes(site_id,parent_id,depth,name) VALUES(%s,%s,%s,%s)",(SITE,parent,depth,name))
        for i,gid in enumerate(['gw-a','gw-b']):
            db.execute("""INSERT INTO push_gateways(site_id,gateway_id,name,location,token_digest,timeout_s,outputs,control_seen)
                VALUES(%s,%s,%s,'','',180,%s,clock_timestamp())""",(SITE,gid,gid,Jsonb([output])))
            db.execute("INSERT INTO inventory_assignments(site_id,asset,zone_id) VALUES(%s,%s,%s)",(SITE,'gateway:'+gid,4+i))
            db.execute("INSERT INTO points VALUES(%s,%s,%s,'push',0,1,%s,'operating')",
                       (SITE,'p'+str(i),gid,Jsonb(dict(unit='degC',gateway_id=gid))))
    app=FastAPI()
    app.middleware("http")(ops.protect)
    app.include_router(manage)
    app.include_router(staff)
    app.get("/local/test")(lambda: {"secret":1})
    app.get("/")(lambda: {"ok":True})
    c=TestClient(app,headers={"Sec-Fetch-Site":"same-origin","X-Sensor-Console":"1"})
    root=("bootstrap",os.environ["ADMIN_API_KEY"])
    url="/api/v1/manage/inventory/team"
    session="/api/v1/staff/session"
    def save(**kw):
        res=c.post(url,json=kw,auth=root)
        assert res.status_code==200,res.text
        return kw["username"],res.json()["key"]
    def find(actor):
        return next(u for u in c.get(url,auth=root).json()["members"] if u["actor"]==actor)
    v=save(username="viewer",role="viewer",facilities=[2])
    op=save(username="operator",role="operator",facilities=[2])
    a=save(username="admin",role="admin",facilities=[])
    assert c.get(url,auth=a).status_code==200
    assert c.get("/",auth=v).status_code==200
    assert c.get("/local/test",auth=v).status_code==401
    assert c.get(url,auth=v).status_code==403
    assert c.get(session,auth=v,headers={"Sec-Fetch-Site":"cross-site"}).status_code==403
    assert [p["point_id"] for p in c.get(session,auth=v).json()["points"]]==["p0"]
    note="/api/v1/staff/notes"
    body=dict(point_id="p0",note="checked")
    assert c.post(note,auth=v,json=body).status_code==403
    assert c.post(note,auth=op,json=body).status_code==200
    assert c.post(note,auth=op,json={**body,"point_id":"p1"}).status_code==403
    cmd="/api/v1/staff/commands/"
    order=dict(**output,command_id=str(uuid.uuid4()),desired=True,reason="test")
    assert c.post(cmd+"gw-a",auth=op,json=order).status_code==403
    change=dict(username="operator",role="operator",facilities=[2],can_control=True,version=find("operator")["version"])
    new=save(**change)
    assert c.post(url,auth=root,json=change).status_code==409
    assert c.get(session,auth=op).status_code==401
    assert c.post(cmd+"gw-b",auth=new,json=order).status_code==403
    res=c.post(cmd+"gw-a",auth=new,json=order)
    assert res.status_code==200,res.text
    save(username="operator",role="operator",facilities=[2],action="suspend",version=find("operator")["version"])
    assert c.get(session,auth=new).status_code==401
    assert c.get("/",auth=new).status_code==401
    print("Facility isolation, roles, notes, control, version checks and suspension passed")


if __name__=="__main__":
    run()

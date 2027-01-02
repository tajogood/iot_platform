import asyncio
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from gateway import local
from gateway.edge import Edge
from gateway.outbox import Outbox,utc
from packaging_http import console


class Offline(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.state=self.root/"state"
        self.state.mkdir()
        root=patch.object(console,"ROOT",self.root)
        root.start()
        self.addCleanup(root.stop)
        self.cfg=dict(base="https://site.invalid",gid="gw-02",key="private-token",
                      modbus="127.0.0.1",mqtt="broker.local",password="private-password")
        (self.root/"site.json").write_text(json.dumps(self.cfg))
        self.box=Outbox(self.state/"http-gw-02.db","gw-02")
        self.addCleanup(self.box.db.close)
        self.db=self.box.db
        self.edge=self.start(self.cfg)
        self.rows=[dict(point_id="site.field.env.temp",seconds=30,edge=dict(driver="modbus",channel=1))]
        self.edge.sync(200,dict(inputs=self.rows),None,None)
        self.edge.sync(0,None,None,None)

    def start(self,cfg):
        edge=Edge(self.state,"gw-02",cfg)
        edge.db=self.db
        local.restore(self.db,edge)
        return edge

    def status(self):
        return console.request("/status",{})

    def test_offline_restart_expiry_and_revocation(self):
        edge=self.start(self.cfg)
        self.assertEqual(edge.plan,self.rows)
        with patch("gateway.local.time.time",return_value=time.time()+86401):
            self.assertFalse(self.start(self.cfg).plan)
        edge.sync(200,dict(inputs=self.rows),None,None)
        edge.sync(401,None,None,None)
        self.assertFalse(self.start(self.cfg).plan)
        edge.sync(200,dict(inputs=self.rows),None,None)
        self.assertFalse(self.start(dict(self.cfg,key="new")).plan)

    def test_typed_plan_is_hidden_from_legacy_agents(self):
        self.rows[0]["edge"].update(data_type="float32",byte_order="word")
        self.edge.sync(200,dict(inputs=self.rows),None,None)
        self.assertEqual(local.get(self.db,"plan"),{})
        self.assertEqual(local.get(self.db,"linked_plan"),{})
        self.assertEqual(self.status()["sensors"][0]["byte_order"],"word")
        self.assertEqual(self.start(self.cfg).plan,self.rows)
        self.edge.sync(403,None,None,None)
        self.assertFalse(self.start(self.cfg).plan)

    def test_offline_watch_hysteresis_and_reconnect(self):
        row=dict(self.rows[0],operating=True,revision=4,unit="degC")
        self.edge.sync(200,dict(inputs=[row]),None,None)
        pid=row["point_id"]
        body=dict(point=pid,revision=4,local="",low=27,high=30,seconds=5)
        for change in (dict(seconds=4),dict(seconds=30),dict(low=31),dict(revision=5)):
            with self.assertRaises(ValueError):
                console.request("/watch",dict(body,**change))
        console.request("/watch",body)
        def sample(value):
            self.box.add([dict(point_id=pid,ts=utc(),value=value,quality="good" if value!=None else "comm_error")])
            local.worker(self.db,self.edge)
            return self.edge.period(row)
        self.assertEqual(sample(32),30)
        self.edge.sync(0,None,None,None)
        local.worker(self.db,self.edge)
        self.assertEqual(self.edge.period(row),30)
        self.assertEqual(sample(30),5)
        self.assertEqual(self.status()["watch_states"][pid],"active")
        self.assertEqual(sample(28),5)
        self.assertEqual(sample(27),30)
        self.assertEqual(sample(32),5)
        self.assertEqual(sample(None),30)
        self.assertEqual(sample(31),5)
        self.edge.sync(200,dict(inputs=[row]),None,None)
        self.assertEqual(self.edge.period(row),30)
        self.edge=self.start(self.cfg)
        self.edge.sync(503,None,None,None)
        self.assertEqual(sample(31),5)
        self.edge.sync(200,dict(inputs=[dict(row,revision=5)]),None,None)
        self.edge.sync(0,None,None,None)
        self.assertEqual(sample(31),30)
        self.assertEqual(self.status()["watch_states"][pid],"blocked")
        self.assertEqual(console.request("/watch",dict(point=pid,remove=True))["watches"],{})

    def test_offline_fast_polling_expiry_and_ha(self):
        row=dict(self.rows[0],operating=True,revision=4,unit="degC",
                 edge=dict(driver="modbus",device=1,channel=1,multiplier=1))
        self.edge.sync(200,dict(inputs=[row]),None,None)
        pid=row["point_id"]
        body=dict(point=pid,revision=4,local="",low=27,high=30,seconds=5)
        console.request("/watch",body)
        self.edge.sync(0,None,None,None)
        with patch.object(self.edge,"read_words",return_value=[31]):
            asyncio.run(self.edge.cycle(self.box))
            local.worker(self.db,self.edge)
            self.assertLessEqual(self.edge.due[pid]-time.monotonic(),5)
            self.edge.due.clear()
            asyncio.run(self.edge.cycle(self.box))
            self.assertLessEqual(self.edge.due[pid]-time.monotonic(),5)
        with patch("gateway.local.time.time",return_value=time.time()+20):
            for _ in range(2):
                local.worker(self.db,self.edge)
                self.assertEqual(self.edge.period(row),30)
        self.edge.config["ha_peer"]="gw-03"
        local.worker(self.db,self.edge)
        self.assertEqual(self.status()["watch_states"][pid],"blocked")
        with self.assertRaises(ValueError):
            local.configure_watch(self.db,self.edge.config,body)
        self.edge.config.pop("ha_peer")
        self.edge.deadline=0
        local.worker(self.db,self.edge)
        self.assertEqual(self.edge.period(row),30)

    def test_last_value_and_retry(self):
        self.edge.save(self.box,dict(self.rows[0],edge=dict(multiplier=.1)),200,utc())
        mid,body,_=self.box.next_due()
        self.box.failed(mid,0,"http_422",True)
        self.assertEqual(self.status()["counts"]["held"],1)
        console.request("/retry",dict(id=mid))
        self.assertEqual(self.box.next_due()[:2],(mid,body))
        with self.assertRaises(ValueError):
            console.request("/retry",dict(id=mid))
        self.box.confirmed(mid)
        s=self.status()
        self.assertEqual(s["sensors"][0]["last"]["value"],20)
        self.assertEqual(s["counts"]["total"],0)
        self.assertNotIn("private-",json.dumps(s))
        with self.db:
            for i in range(310):
                local.log(self.db,"sensor",str(i))
        self.assertEqual(self.db.execute("SELECT count(*) FROM local_events").fetchone()[0],300)

    def test_polling_summary(self):
        self.edge.poller.reads=4
        self.edge.poller.merged=496
        local.worker(self.db,self.edge)
        self.assertEqual(self.status()["polling"],dict(reads=4,merged=496,waiting=0,fallbacks=0))

    def test_local_setting_and_conflict(self):
        fields=self.status()["fields"]
        for invalid in (dict(mqtt="other.local"),dict(modbus_port=65536),dict(bacnet="10.0.0.1")):
            with self.assertRaises(ValueError):
                console.request("/settings",dict(revision="",fields=dict(fields,**invalid)))
        request=dict(revision="",fields=dict(fields,modbus_port=1502))
        s=console.request("/settings",request)
        self.assertFalse(s["applied"])
        self.edge.refresh(self.db)
        self.assertEqual(self.edge.config["modbus_port"],1502)
        self.assertTrue(self.status()["applied"])
        self.assertEqual(self.edge.config["password"],self.cfg["password"])
        with self.assertRaises(ValueError):
            console.request("/settings",request)

    def test_authorized_link_change_and_local_override(self):
        self.assertIsNone(self.edge.health()["catalog"])
        body=dict(revision="",fields=self.status()["fields"],allow_changes=True,
                  links=[dict(id="bus",driver="rtu",path="COM1" if os.name=="nt" else "/dev/ttyUSB1",
                              baud=9600,parity="N",stop=1)])
        for value in ("bad=127.0.0.1:502","=example.org:502","=127.0.0.1:65536","=0.0.0.0:502"):
            with self.assertRaises(ValueError):
                console.request("/settings",dict(body,targets=value))
        state=console.request("/settings",dict(body,targets="=127.0.0.1:1502"))
        self.edge.refresh(self.db)
        catalog=self.edge.health()["catalog"]
        self.assertEqual(catalog["rows"][""]["allowed"],["127.0.0.1:1502","127.0.0.1:502"])
        for secret in ("COM1","/dev","private-token","private-password"):
            self.assertNotIn(secret,str(catalog))
        spec=dict(driver="rtu",link="bus",device=1,channel=0,multiplier=1)
        self.edge.plan=[dict(point_id="temp",edge=spec,seconds=30)]
        def check_job(before,after,read):
            self.edge.due={"temp":time.monotonic()+600}
            self.edge.link_job=dict(id="job",expires=time.time()+60,link="bus",before=before,
                after=after,revision=self.edge.config["local_revision"],specs={"temp":spec})
            with patch.object(self.edge,"read_words",side_effect=read):
                asyncio.run(self.edge.cycle(self.box))
            return self.edge.link_result()["code"]
        def read(spec,count,cfg):
            self.assertEqual(cfg["links"]["bus"]["baud"],19200)
            return [1]
        self.assertEqual(check_job("9600/N/1","19200/E/2",read),"ok")
        self.assertEqual(console.profile()["links"]["bus"]["parity"],"E")
        with self.assertRaises(ValueError):
            console.request("/settings",dict(body,revision=state["revision"]))
        def override(*args):
            state=self.status()
            console.request("/settings",dict(body,revision=state["revision"],allow_changes=False))
            return [1]
        self.assertEqual(check_job("19200/E/2","38400/N/1",override),"changed")
        self.edge.refresh(self.db)
        self.assertIsNone(self.edge.health()["catalog"])
        self.assertEqual(console.profile()["links"]["bus"]["baud"],9600)

    def test_local_http(self):
        import threading
        from http.client import HTTPConnection
        from contextlib import closing
        with console.HTTPServer(("127.0.0.1",0),console.Console) as server:
            server.host="127.0.0.1:"+str(server.server_port)
            server.token="local-test"
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                with closing(HTTPConnection(server.host,timeout=3)) as client:
                    client.request("GET","/")
                    page=client.getresponse()
                    self.assertEqual(page.status,200)
                    self.assertIn("현장 관리 콘솔",page.read().decode())
                for origin,token,code in [("http://external.invalid",server.token,403),
                        ("http://"+server.host,"wrong",403),("http://"+server.host,server.token,200)]:
                    with closing(HTTPConnection(server.host,timeout=3)) as client:
                        client.request("POST","/status","{}",{"X-Session":token,"Origin":origin})
                        res=client.getresponse()
                        self.assertEqual(res.status,code)
                        body=res.read().decode()
                        self.assertNotIn("private-",body)
                        if code==200:
                            self.assertEqual(json.loads(body)["sensors"][0]["driver"],"modbus")
            finally:
                server.shutdown()
                thread.join()

    def test_serial_settings(self):
        fields=self.status()["fields"]
        bus=dict(id="line1",driver="rtu",path="COM3" if os.name=="nt" else "/dev/ttyUSB0",baud="9600",parity="E",stop="1")
        def save(*links):
            return console.request("/settings",dict(fields=fields,links=list(links),revision=self.status()["revision"]))
        for bad in (dict(path="socket://localhost:1234"),dict(path="/dev/ttyUSB0/../null"),dict(baud=0),dict(parity="X"),dict(stop="3")):
            with self.assertRaises(ValueError):
                save(dict(bus,**bad))
        with self.assertRaises(ValueError):
            save(bus,dict(bus,id="line2"))
        self.assertEqual(save(bus)["links"]["line1"]["baud"],9600)
        self.edge.refresh(self.db)
        self.assertEqual(self.edge.health()["links"],{"line1":"rtu"})
        self.assertNotIn(bus["path"],json.dumps(self.edge.health()))

    def test_named_device_refresh_and_protection(self):
        link=dict(id="meter-b",driver="modbus",host="192.168.1.20",port=502)
        fields=self.status()["fields"]
        def update(links):
            return console.request("/settings",dict(fields=fields,links=links,revision=self.status()["revision"]))
        for bad in [[link,link],[dict(link,port=0)],[dict(link,driver="bacnet")],[dict(link,id="a.b")]]:
            with self.assertRaises(ValueError):
                update(bad)
        update([link])
        self.edge.refresh(self.db)
        self.assertEqual(self.edge.health()["links"],{"meter-b":"modbus"})
        self.assertNotIn(link["host"],json.dumps(self.edge.health()))
        row=dict(self.rows[0],edge=dict(self.rows[0]["edge"],link="meter-b"))
        self.edge.sync(200,dict(inputs=[row]),None,None)
        self.assertEqual(self.status()["sensors"][0]["link"],"meter-b")
        with self.assertRaises(ValueError):
            update([])
        self.assertEqual(local.get(self.db,"plan"),{})
        self.assertEqual(self.start(self.edge.config).plan,[row])
        self.edge.sync(200,dict(inputs=[]),None,None)
        self.assertEqual(update([])["links"],{})

    def test_pair_opt_in(self):
        fields=self.status()["fields"]
        for peer in ("gw-02","gw-01","bad/peer"):
            with self.assertRaises(ValueError):
                console.request("/settings",dict(revision="",fields=fields,ha_peer=peer))
        result=console.request("/settings",dict(revision="",fields=fields,ha_peer="gw-03"))
        self.assertEqual(result["ha_peer"],"gw-03")
        self.edge.refresh(self.db)
        self.assertFalse(self.edge.plan)
        self.assertEqual(self.edge.health()["ha_peer"],"gw-03")
        self.assertEqual(self.edge.health()["ha_tcp"],[""])
        self.assertNotIn("gw-03",json.dumps(console.request("/backup",{})))

import asyncio
import base64
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch, AsyncMock, Mock
from uuid import uuid4

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from gateway.edge import Edge
from gateway.outbox import Outbox,utc
from gateway.remote import Agent,VERSION
from gateway.upgrade import stage
from packaging_http.build import build
from packaging_http import service


class EdgeChecks(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name)
        self.root=self.home/".larix-iot"
        self.folder=self.root/"state"
        self.folder.mkdir(parents=True)
        self.agent=Agent(self.folder,"gw-02")

    def test_local_modbus(self):
        import socketserver
        from threading import Thread
        class Meter(socketserver.StreamRequestHandler):
            def handle(self):
                req=self.rfile.read(12)
                if req[6:]==bytes([1,4,0,17,0,2]):
                    self.wfile.write(req[:4]+bytes([0,7,1,4,4,0,0,0x41,0xbc]))
                elif req[6:]==bytes([1,4,0,17,0,1]):
                    self.wfile.write(req[:4]+bytes([0,5,1,4,2,0,210]))
        with socketserver.TCPServer(("127.0.0.1",0),Meter) as meter:
            t=Thread(target=meter.handle_request,daemon=True)
            t.start()
            edge=Edge(self.folder,"gw-02",dict(modbus="127.0.0.1",modbus_port=meter.server_address[1]))
            self.assertEqual(edge.modbus(dict(channel=17,device=1)),210)
            t.join(3)
            t=Thread(target=meter.handle_request,daemon=True)
            t.start()
            self.assertEqual(edge.modbus(dict(channel=17,device=1,data_type="float32",byte_order="word")),23.5)
            t.join(3)

    @unittest.skipUnless(sys.platform.startswith("linux"),"Linux PTY")
    def test_rtu_multidrop(self):
        import select
        import tty
        from threading import Thread
        from pymodbus.framer.rtu import FramerRTU
        master,slave=os.openpty()
        self.addCleanup(os.close,master)
        self.addCleanup(os.close,slave)
        tty.setraw(slave)
        cfg=dict(links={"line1":dict(driver="rtu",path=os.ttyname(slave),baud=9600,parity="N",stop=1)})
        edge=Edge(self.folder,"gw-02",cfg)
        box=Outbox(self.folder/"serial.db","gw-02")
        self.addCleanup(box.db.close)
        def frame(body):
            return body+FramerRTU.compute_CRC(body).to_bytes(2,"big")
        requests=[]
        def meter():
            for val in (175,238,255,190,190):
                req=b""
                while len(req)<8:
                    if not select.select([master],[],[],4)[0]:
                        return
                    req+=os.read(master,8-len(req))
                requests.append(req)
                reply=frame(req[:2]+(bytes([4,0,1,0,val]) if val==190 else bytes([2,0,val])))
                if val==255:
                    reply=reply[:-1]+bytes([reply[-1]^1])
                os.write(master,reply)
        thread=Thread(target=meter,daemon=True)
        thread.start()
        pairs=[(1,3),(2,4),(3,4),(4,3)]
        plan=[dict(point_id="site.a.room.m"+str(unit),seconds=60,edge=dict(driver="rtu",link="line1",
              channel=17,device=unit,function=fc,multiplier=0.1)) for unit,fc in pairs]
        plan[-1]["edge"].update(data_type="uint32",multiplier=1)
        edge.sync(200,dict(inputs=plan),None,self.agent)
        asyncio.run(edge.cycle(box))
        self.agent.edge=edge
        task=dict(action="probe",id=str(uuid4()),boot=self.agent.boot,expires=time.time()+90,
                  point_id=plan[-1]["point_id"],edge=plan[-1]["edge"])
        self.agent.apply(task)
        asyncio.run(edge.cycle(box))
        self.agent.apply(task)
        asyncio.run(edge.cycle(box))
        self.assertEqual(edge.health()["probe_result"]["words"],[1,190])
        self.assertEqual(edge.health()["probe_result"]["code"],"ok")
        thread.join(5)
        self.assertEqual(requests,[frame(bytes([unit,fc,0,17,0,2 if unit==4 else 1])) for unit,fc in pairs+[(4,3)]])
        rows=[json.loads(x[0])["readings"][0] for x in box.db.execute("SELECT body FROM pending ORDER BY rowid")]
        self.assertEqual([r["value"] for r in rows],[17.5,23.8,None,65726])
        self.assertEqual(rows[2]["quality"],"comm_error")
        self.assertEqual(edge.errors,{"site.a.room.m3"})

    def test_inputs(self):
        edge=Edge(self.folder,"gw-02",{"modbus":"meter","bacnet":"bac","mqtt":"broker"})
        box=Outbox(self.folder/"test.db","gw-02")
        self.addCleanup(box.db.close)
        plan=[dict(point_id="site.a.room."+driver,seconds=60,edge=dict(driver=driver,channel=2,
                   device=1,topic="larix/temp",multiplier=0.1)) for driver in ("modbus","bacnet","mqtt")]
        edge.sync(200,dict(inputs=plan),None,self.agent)
        edge.read_words=Mock(return_value=[100])
        edge.bacnet=AsyncMock(return_value=250)
        edge.mqtt=Mock()
        edge.events.put(("larix/temp",b"11",utc()))
        asyncio.run(edge.cycle(box))
        asyncio.run(edge.cycle(box))
        rows=[json.loads(x[0])["readings"][0] for x in box.db.execute("SELECT body FROM pending")]
        self.assertEqual({r["point_id"].split(".")[-1]:r["value"] for r in rows},
                         {"modbus":10,"bacnet":25,"mqtt":1.1})
        edge.sync(403,None,None,self.agent)
        edge.events.put(("larix/temp",b"99",utc()))
        asyncio.run(edge.cycle(box))
        self.assertEqual(box.count(),3)

    def test_signed_install(self):
        system=platform.system()
        package=build(system)
        key=Ed25519PrivateKey.generate()
        public=base64.b64encode(key.public_key().public_bytes_raw()).decode()
        signature=key.sign(("larix:"+system+":"+VERSION+":").encode()+base64.b64decode(package["data"]))
        request=dict(target=VERSION,id=str(uuid4()),boot=self.agent.boot,expires=time.time()+140)
        endpoint=Mock()
        package["signature"]=base64.b64encode(bytes(64)).decode()
        endpoint.post.return_value=(200,package)
        (self.root/"site.json").write_text(json.dumps(dict(public_key=public)))
        with patch.dict(os.environ,HOME=str(self.home)),patch("gateway.upgrade.VERSION","1.0.0"):
            with self.assertRaises(InvalidSignature):
                stage(endpoint,request,self.agent,public)
            self.assertFalse((self.root/VERSION).exists())
            package["signature"]=base64.b64encode(signature).decode()
            with self.assertRaises(SystemExit) as status:
                stage(endpoint,request,self.agent,public)
            self.assertEqual(status.exception.code,42)
            self.assertTrue((self.root/VERSION/"launcher.py").exists())
            self.assertEqual(json.loads((self.root/"pending.json").read_text())["id"],request["id"])

    def test_supervisor_rollback(self):
        active=self.root/"active.json"
        pending=self.root/"pending.json"
        active.write_text('{"version":"1.0.0"}')
        pending.write_text('{"target":"1.1.0","id":"qa"}')
        failed=Mock()
        failed.poll.return_value=1
        with patch.multiple(service,ROOT=self.root,ACTIVE=active,PENDING=pending,READY=self.root/"ready.json"), \
                patch.object(subprocess,"Popen",side_effect=[failed,KeyboardInterrupt]) as start:
            with self.assertRaises(KeyboardInterrupt):
                service.supervise()
            self.assertEqual(start.call_args.kwargs["cwd"],self.root/"1.0.0")
            self.assertFalse(pending.exists())

    def test_two_meters_one_register(self):
        import socketserver
        import threading
        from contextlib import ExitStack
        class Meter(socketserver.StreamRequestHandler):
            def handle(self):
                req=self.rfile.read(12)
                if req[6:]==bytes([1,4,0,17,0,2]):
                    self.wfile.write(req[:4]+bytes([0,7,1,4,4,0,0,0x41,0xbc]))
                elif req[6:]==bytes([1,4,0,17,0,1]):
                    self.wfile.write(req[:4]+bytes([0,5,1,4,2,0,self.server.value]))
        links={}
        with ExitStack() as stack:
            for name,value in (("east",175),("west",238)):
                meter=stack.enter_context(socketserver.TCPServer(("127.0.0.1",0),Meter))
                meter.value=value
                links[name]=dict(driver="modbus",host="127.0.0.1",port=meter.server_address[1])
                threading.Thread(target=meter.handle_request,daemon=True).start()
            edge=Edge(self.folder,"gw-02",dict(links=links))
            plan=[dict(point_id="farm.room.env."+name,seconds=30,edge=dict(
                driver="modbus",link=name,channel=17,device=1,multiplier=.1)) for name in ("east","west","missing")]
            edge.sync(200,dict(inputs=plan),None,None)
            box=Outbox(self.folder/"test.db","gw-02")
            self.addCleanup(box.db.close)
            asyncio.run(edge.cycle(box))
            samples=[json.loads(x[0])["readings"][0] for x in box.db.execute("SELECT body FROM pending ORDER BY rowid")]
            self.assertEqual({r["point_id"].split(".")[-1]:r["value"] for r in samples},{"east":17.5,"west":23.8,"missing":None})
            self.assertEqual(next(r for r in samples if r["point_id"].endswith("missing"))["quality"],"comm_error")
            edge.config["modbus"]="127.0.0.1"
            with self.assertRaises(ValueError):
                edge.address(dict(driver="modbus",link="missing"))
            edge.config.update(local="127.0.0.1",links={"unit":dict(driver="bacnet",host="192.168.1.23",port=47820)})
            edge.bac=Mock(read_property=AsyncMock(return_value=19.5))
            asyncio.run(edge.bacnet(dict(channel=5,link="unit")))
            edge.bac.read_property.assert_awaited_once_with("192.168.1.23:47820","analog-value,5","present-value")

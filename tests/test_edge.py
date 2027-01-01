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
                if req[6:]==bytes([1,4,0,17,0,1]):
                    self.wfile.write(req[:4]+bytes([0,5,1,4,2,0,210]))
        with socketserver.TCPServer(("127.0.0.1",0),Meter) as meter:
            t=Thread(target=meter.handle_request,daemon=True)
            t.start()
            edge=Edge(self.folder,"gw-02",dict(modbus="127.0.0.1",modbus_port=meter.server_address[1]))
            self.assertEqual(edge.modbus(dict(channel=17,device=1)),210)
            t.join(3)

    def test_inputs(self):
        edge=Edge(self.folder,"gw-02",{"modbus":"meter","bacnet":"bac","mqtt":"broker"})
        box=Outbox(self.folder/"test.db","gw-02")
        self.addCleanup(box.db.close)
        plan=[dict(point_id="site.a.room."+driver,seconds=60,edge=dict(driver=driver,channel=2,
                   device=1,topic="larix/temp",multiplier=0.1)) for driver in ("modbus","bacnet","mqtt")]
        edge.sync(200,dict(inputs=plan),None,self.agent)
        edge.modbus=Mock(return_value=100)
        edge.bacnet=AsyncMock(return_value=250)
        edge.mqtt=Mock()
        edge.events.put(("larix/temp",b"11",utc()))
        asyncio.run(edge.cycle(box))
        asyncio.run(edge.cycle(box))
        rows=[json.loads(x[0])["readings"][0] for x in box.db.execute("SELECT body FROM pending")]
        self.assertEqual([r["value"] for r in rows],[10,25,1.1])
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

import base64
import hashlib
from http.server import HTTPServer, BaseHTTPRequestHandler
import io
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import threading
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from packaging_http.build import build, VERSION


class Packages(unittest.TestCase):
    def setUp(self):
        content=(ROOT/"web/agentPackages.ts").read_text()
        self.assertIn('export const version="'+VERSION+'"',content)
        self.packs=json.loads(content.split("export const packages=")[1])

    def archive(self,name):
        payload=base64.b64decode(self.packs[name]["data"])
        self.assertEqual(hashlib.sha256(payload).hexdigest(),self.packs[name]["sha"])
        return ZipFile(io.BytesIO(payload))

    def test_downloads(self):
        for system in ("Windows","Linux","Darwin"):
            with self.archive(system) as z, ZipFile(io.BytesIO(base64.b64decode(build(system)["data"]))) as source:
                self.assertEqual(z.namelist(),source.namelist())
                for name in z.namelist():
                    self.assertEqual(z.read(name),source.read(name),name)
                self.assertEqual(z.read("target.txt").decode(),system)
                self.assertIn("start.cmd" if system=="Windows" else "start.sh",z.namelist())

    @unittest.skipUnless(platform.system()=="Linux","Linux install smoke test")
    def test_linux(self):
        with tempfile.TemporaryDirectory() as tmp:
            home=Path(tmp)
            env=dict(HOME=tmp,PATH=os.environ["PATH"],PYTHONNOUSERSITE="1")
            with self.archive("Linux") as z:
                z.extractall(tmp)
            def command(*args,body=None):
                return subprocess.check_output(args,cwd=tmp,env=env,input=body,text=True,timeout=10)
            command("sh","install.sh")
            launcher=str(home/".larix-iot"/VERSION/"launcher.py")
            cli=[sys.executable,"-S",launcher,"gw-02"]
            mid=command(*cli,"add",body='[{"point_id":"sample","value":10}]').strip()
            command("sh","install.sh")
            self.assertEqual(json.loads(command(*cli,"status"))["pending"],1)
            posts=[]
            delivered=threading.Event()
            class Receiver(BaseHTTPRequestHandler):
                def do_POST(self):
                    body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                    posts.append((self.path,self.headers.get("X-Gateway-Key"),body))
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(json.dumps({"message_id":body.get("message_id")}).encode())
                    if self.path.endswith("/readings"):
                        delivered.set()
            with HTTPServer(("127.0.0.1",0),Receiver) as server:
                thread=threading.Thread(target=server.serve_forever,daemon=True)
                thread.start()
                env.update(IOT_URL="http://127.0.0.1:"+str(server.server_port),GW_KEY="example")
                proc=subprocess.Popen([*cli,"run"],cwd=tmp,env=env)
                try:
                    self.assertTrue(delivered.wait(5))
                    self.assertEqual(posts[0][:2],("/api/v1/gateways/gw-02/heartbeat","example"))
                    self.assertEqual(posts[0][2]["remote"]["version"],VERSION)
                    self.assertEqual(posts[1][2]["message_id"],mid)
                finally:
                    proc.terminate()
                    proc.wait(timeout=5)
                    server.shutdown()
                    thread.join()

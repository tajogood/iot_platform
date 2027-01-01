from contextlib import closing
import base64
import hashlib
from http.client import HTTPConnection
from http.server import HTTPServer, BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import platform
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from packaging_http import wizard

ROOT=Path(__file__).resolve().parents[1]


class Installer(unittest.TestCase):
    @unittest.skipUnless(platform.system()=="Linux","dpkg-deb verification")
    def test_debs(self):
        pack=json.loads((ROOT/"web/debPackages.ts").read_text().split("export const linux=")[1])
        self.assertEqual(pack["version"],wizard.VERSION)
        self.assertEqual(set(pack["targets"]),{"ubuntu22.04","ubuntu24.04","debian12","debian13"})
        for key,entry in pack["targets"].items():
            with self.subTest(target=key),tempfile.TemporaryDirectory() as tmp:
                path=Path(tmp)
                data=base64.b64decode(entry["prefix"])+base64.b64decode(pack["body"])
                self.assertEqual(hashlib.sha256(data).hexdigest(),entry["sha"])
                package=path/"package.deb"
                package.write_bytes(data)
                subprocess.run(["dpkg-deb","-R",package,path/"tree"],check=True)
                tree=path/"tree"
                app=tree/"usr/share/larix-edge"
                for name in ("wizard.py","wizard.html"):
                    self.assertEqual((app/name).read_bytes(),(ROOT/"packaging_http"/name).read_bytes())
                self.assertTrue(os.access(tree/"usr/bin/larix-setup",os.X_OK))
                script=(tree/"DEBIAN/preinst").read_text()
                distro="ubuntu" if key.startswith("ubuntu") else "debian"
                for release,ok in [(key[len(distro):],True),("99",False)]:
                    (path/"os-release").write_text(f"ID={distro}\nVERSION_ID={release}\n")
                    ret=subprocess.run(["sh","-s","install"],cwd=path,input=script.replace("/etc/os-release","./os-release"),
                                       text=True,capture_output=True)
                    self.assertEqual(ret.returncode==0,ok)
                subprocess.run(["/usr/bin/python3","install.py"],cwd=app,env=dict(os.environ,HOME=tmp),
                               stdout=subprocess.PIPE,check=True)
                self.assertTrue((path/".larix-iot"/wizard.VERSION/"service.py").is_file())

    def test_session(self):
        class Receiver(BaseHTTPRequestHandler):
            def do_POST(self):
                ok=self.path=="/api/v1/gateways/gw-02/heartbeat" and self.headers.get("X-Gateway-Key")=="sample"
                self.send_response(200 if ok else 401)
                self.end_headers()
                self.wfile.write(b'{"ok":true}')
            def log_message(self,*args):
                pass
        with tempfile.TemporaryDirectory() as tmp,patch.object(wizard,"ROOT",Path(tmp)), \
                HTTPServer(("127.0.0.1",0),wizard.Wizard) as ui, HTTPServer(("127.0.0.1",0),Receiver) as api:
            ui.host="127.0.0.1:"+str(ui.server_port)
            ui.token="ticket"
            ui.verified=None
            for srv in (ui,api):
                threading.Thread(target=srv.serve_forever,daemon=True).start()
            def send(action,token="ticket",**changes):
                body=dict(gid="gw-02",key="sample",base="http://127.0.0.1:"+str(api.server_port))
                body.update(changes)
                with closing(HTTPConnection(ui.host,timeout=5)) as client:
                    client.request("POST","/"+action,json.dumps(body),{"Origin":"http://"+ui.host,"X-Session":token})
                    response=client.getresponse()
                    return response.status,json.loads(response.read())
            try:
                self.assertEqual(send("check","invalid")[0],403)
                self.assertIn("error",send("apply")[1])
                self.assertFalse(send("check",key="wrong")[1]["rows"][0][0])
                self.assertTrue(send("check")[1]["rows"][0][0])
                self.assertIn("error",send("apply",key="changed")[1])
                self.assertIn("message",send("apply")[1])
                self.assertTrue(ui.complete)
                self.assertEqual(json.loads((Path(tmp)/"site.json").read_text())["gid"],"gw-02")
                self.assertIn("error",send("apply")[1])
            finally:
                ui.shutdown()
                api.shutdown()

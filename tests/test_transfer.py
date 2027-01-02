import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from gateway.transfer import backup, digest, inspect_backup
from gateway.outbox import Outbox
from packaging_http import console, wizard


class Transfer(unittest.TestCase):
    def setUp(self):
        home=tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.root=Path(home.name)
        for mod in (console,wizard):
            change=patch.object(mod,"ROOT",self.root)
            change.start()
            self.addCleanup(change.stop)
        self.path=self.root/"site.json"
        self.serial="COM3" if os.name=="nt" else "/dev/ttyUSB0"
        self.cfg=dict(gid="gw-02",base="https://example.org/plant",key="hidden-key",
            mqtt="broker.local",username="hidden-user",password="hidden-password",public_key="hidden-ota",
            allow_link_changes=True,approved_tcp={"meter":["10.0.0.8:502"]},
            links=dict(meter=dict(driver="modbus",host="10.0.0.5",port=1502),
                       line=dict(driver="rtu",path=self.serial,baud=19200,parity="E",stop=1)))
        self.path.write_text(json.dumps(self.cfg))
        self.pkg=console.request("/backup",{})
        self.values=dict(**self.pkg["data"]["fields"],gid="gw-02",base=self.cfg["base"]+"/",
                         key="new-key",username="new-user",password="new-password",
                         serial_line=self.serial,backup=self.pkg)
        self.values={k:str(v) if k.endswith("_port") else v for k,v in self.values.items()}

    def test_private_and_portable(self):
        for value in ("hidden-","10.0.0.8","allow_link_changes","example.org"):
            self.assertNotIn(value,json.dumps(self.pkg))
        self.assertTrue(self.pkg["data"]["mqtt_login"])
        self.assertEqual(console.request("/preview",self.pkg),self.pkg["data"])
        self.assertEqual(json.loads(self.path.read_text()),self.cfg)
        received=wizard.config(self.values)
        self.assertEqual(received["links"],self.cfg["links"])
        self.assertEqual(received["key"],"new-key")
        self.assertNotIn("allow_link_changes",received)
        with self.assertRaises(ValueError):
            wizard.apply(received,False)
        self.assertEqual(json.loads(self.path.read_text()),self.cfg)
        self.path.unlink()
        wizard.apply(received,False)
        self.assertEqual(json.loads(self.path.read_text()),received)

    def test_binding_integrity_and_validation(self):
        for key,value in (("gid","gw-03"),("base","https://example.org/other"),("serial_line","invalid"),("username","")):
            with self.assertRaises(ValueError):
                wizard.config(dict(self.values,**{key:value}))
        package=copy.deepcopy(self.pkg)
        package["data"]["links"]["meter"]["port"]=502
        with self.assertRaises(ValueError):
            inspect_backup(self.cfg,package)
        for extra in (dict(password="secret"),dict(port=99999),dict(driver="shell")):
            package=copy.deepcopy(self.pkg)
            package["data"]["links"]["meter"].update(extra)
            package["checksum"]=digest(package["data"])
            with self.assertRaises(ValueError):
                inspect_backup(self.cfg,package)
        self.assertEqual(json.loads(self.path.read_text()),self.cfg)

    def test_serial_mapping(self):
        self.pkg["data"]["links"]["line"]["path"]="COM2" if os.name!="nt" else "/dev/ttyS2"
        self.pkg["checksum"]=digest(self.pkg["data"])
        self.assertEqual(wizard.config(self.values)["links"]["line"]["path"],self.serial)

    def test_preview_preserves_broker_and_revision(self):
        other=backup(dict(self.cfg,mqtt="another.local"))
        self.assertIn("error",console.request("/preview",other))
        state=self.root/"state"
        state.mkdir()
        box=Outbox(state/"http-gw-02.db","gw-02")
        self.addCleanup(box.db.close)
        data=console.request("/preview",self.pkg)
        body=dict(fields=data["fields"],revision="",restoring=True,
                  links=[dict(item,id=name) for name,item in data["links"].items()])
        with patch.object(console,"write",side_effect=OSError),self.assertRaises(OSError):
            console.request("/settings",body)
        self.assertEqual(json.loads(self.path.read_text()),self.cfg)
        console.request("/settings",body)
        with self.assertRaises(ValueError):
            console.request("/settings",body)
        self.assertFalse(console.profile()["allow_link_changes"])
        self.assertEqual(console.profile()["password"],"hidden-password")

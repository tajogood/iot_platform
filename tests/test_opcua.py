import socket
import tempfile
import unittest
from pathlib import Path

from asyncua import Server,ua
from asyncua.crypto.cert_gen import setup_self_signed_certificate
from cryptography.x509.oid import ExtendedKeyUsageOID
from gateway.opcua_driver import endpoint,browse,read


class OpcUaTest(unittest.IsolatedAsyncioTestCase):
    def test_local_endpoint(self):
        for url in ("opc.tcp://localhost","http://localhost:4840","opc.tcp://user:secret@localhost:4840",
                    "opc.tcp://host:4840?token=test","opc.tcp://host:0"):
            with self.assertRaises(ValueError):
                endpoint(url)

    async def test_encrypted(self):
        server=Server()
        await server.init()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            port=sock.getsockname()[1]
        url=f"opc.tcp://localhost:{port}/qa/"
        server.set_endpoint(url.replace("localhost","127.0.0.1"))
        server.set_security_policy([ua.SecurityPolicyType.Basic256Sha256_SignAndEncrypt])
        idx=await server.register_namespace("urn:qa:test")
        node=await server.nodes.objects.add_variable(ua.NodeId("Level",idx),"Level",4.5)
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            for name,uri,usage in (
                ("server",server.get_application_uri(),ExtendedKeyUsageOID.SERVER_AUTH),
                ("client","urn:example.org:FreeOpcUa:opcua-asyncio",ExtendedKeyUsageOID.CLIENT_AUTH)):
                await setup_self_signed_certificate(root/f"ua-{name}.pem",root/f"ua-{name}.der",
                        uri,socket.gethostname(),[usage],{})
            await server.load_certificate(root/"ua-server.der")
            await server.load_private_key(root/"ua-server.pem")
            async with server:
                report,lookup=await browse(url,root)
                tag,=report["tags"]
                key=tag["key"]
                rows=[dict(edge=dict(ua_tag=key))]
                await node.write_value(7.5)
                self.assertEqual(await read(url,root,lookup,rows),{key:7.5})
                other=url.replace("/qa/","/other/")
                self.assertEqual(await read(other,root,lookup,rows),{})
                (root/"ua-server.der").unlink()
                with self.assertRaises(FileNotFoundError):
                    await browse(url,root)

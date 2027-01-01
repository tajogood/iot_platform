"""Offline release operator tool. Keep the Ed25519 private PEM outside the project."""
import base64
from pathlib import Path
import sys
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from build import build, VERSION

if __name__=="__main__":
    key=load_pem_private_key(Path(sys.argv[1]).read_bytes(),password=None)
    dest=Path(sys.argv[2])
    dest.mkdir(parents=True,exist_ok=True)
    for system in ("Windows","Linux","Darwin"):
        data=base64.b64decode(build(system)["data"])
        path=dest/f"{system}-{VERSION}.zip"
        path.write_bytes(data)
        sig=key.sign(("larix:"+system+":"+VERSION+":").encode()+data)
        path.with_suffix(".sig").write_text(base64.b64encode(sig).decode())
    print("Public key:",base64.b64encode(key.public_key().public_bytes_raw()).decode())

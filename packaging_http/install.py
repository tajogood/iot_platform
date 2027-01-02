"""Install only bundled files into a per-user version directory."""
from pathlib import Path
import platform
import shutil
import sys
import tempfile


def install():
    if sys.version_info < (3, 10):
        sys.exit("Python 3.10+ required")
    import sqlite3
    from gateway.remote import VERSION
    source = Path(__file__).resolve().parent
    if platform.system() != (source/"target.txt").read_text().strip():
        sys.exit("Wrong OS package")
    root = Path.home()/".larix-iot"
    root.mkdir(mode=0o700, exist_ok=True)
    dest = root/VERSION
    names = ["console.py","console.html","gateway/local.py","gateway/registers.py","gateway/polling.py","gateway/link_settings.py","gateway/transfer.py","gateway/opcua_driver.py","transport.py", "launcher.py", "gateway/__init__.py", "gateway/remote.py",
             "service.py", "requirements.txt", "gateway/edge.py", "gateway/upgrade.py", "gateway/http_sender.py", "gateway/outbox.py",
             "start.cmd" if platform.system()=="Windows" else "start.sh"]
    if dest.exists():
        if any(not (dest/f).is_file() or (dest/f).read_bytes()!=(source/f).read_bytes() for f in names):
            sys.exit("Existing version differs. Check installation before proceeding.")
    else:
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            staged = Path(tmp)/"agent"
            (staged/"gateway").mkdir(parents=True)
            for f in names:
                shutil.copy2(source/f, staged/f)
            staged.rename(dest)
    print("Installed:", dest)
    print("Start:", dest/names[-1])


if __name__ == "__main__":
    install()

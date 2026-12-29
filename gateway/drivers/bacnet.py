import asyncio
import os
import socket

from bacpypes3.app import Application
from bacpypes3.argparse import SimpleArgumentParser
from bacpypes3.apdu import ErrorRejectAbortNack


class Temperature:
    def __init__(self):
        ip = socket.gethostbyname(os.getenv("BACNET_LOCAL", "127.0.0.1"))
        args = SimpleArgumentParser().parse_args(
            ["--name", "demo-reader", "--instance", "602", "--address", f"{ip}:47811"])
        self.app = Application.from_args(args)

    async def read(self):
        ip = await asyncio.to_thread(socket.gethostbyname, os.getenv("BACNET_HOST", "127.0.0.1"))
        try:
            value = await asyncio.wait_for(self.app.read_property(
                f"{ip}:47810", "analog-value,1", "present-value"), 1.5)
        except ErrorRejectAbortNack as exc:
            raise OSError("BACnet read failed") from exc
        return float(value)

    def close(self):
        self.app.close()

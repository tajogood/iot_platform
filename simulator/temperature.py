"""A local BACnet/IP analog value, 23.5 °C."""
import asyncio
import os
import socket

from bacpypes3.app import Application
from bacpypes3.argparse import SimpleArgumentParser
from bacpypes3.local.analog import AnalogValueObject


async def run():
    ip = socket.gethostbyname(os.getenv("BACNET_BIND", "127.0.0.1"))
    args = SimpleArgumentParser().parse_args(
        ["--name", "demo-temp", "--instance", "601", "--address", f"{ip}:47810"])
    app = Application.from_args(args)
    app.add_object(AnalogValueObject(objectIdentifier=("analog-value", 1),
                                     objectName="exhibition-temperature",
                                     presentValue=23.5, units="degreesCelsius"))
    app.add_object(AnalogValueObject(objectIdentifier=("analog-value", 2),
                                     objectName="room-temperature",
                                     presentValue=24.5, units="degreesCelsius"))
    try:
        await asyncio.Event().wait()
    finally:
        app.close()


if __name__ == "__main__":
    asyncio.run(run())

import asyncio
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from gateway.collect import settings
from gateway.drivers import modbus
from gateway.drivers.bacnet import Temperature
from gateway.outbox import Outbox
from transport import POINT, CONTACT, ENERGY


def test_invalid_csv(tmp_path):
    f = tmp_path/"input.csv"
    text = Path("gateway/points.csv").read_text()
    f.write_text(text.replace("kW", "degC"))
    with pytest.raises(ValueError, match="2행"):
        settings(f)
    f.write_text(text + text.splitlines()[1] + "\n")
    with pytest.raises(ValueError, match=f"{len(text.splitlines())+1}행"):
        settings(f)


def test_process_loss(tmp_path):
    path = tmp_path/"aborted.db"
    subprocess.run([sys.executable, "-c",
                    "import os,sys; from gateway.outbox import Outbox; "
                    "b=Outbox(sys.argv[1]); b.add([{'value':123}]); os._exit(0)", str(path)],
                   check=True)
    box = Outbox(path)
    assert box.count() == 1
    assert '123' in box.db.execute("select body from pending").fetchone()[0]
    assert box.db.execute("pragma integrity_check").fetchone()[0] == "ok"
    box.db.close()


@pytest.mark.parametrize("fc", [5, 6, 15, 16, 22, 23])
def test_blocked_before_send(fc):
    with pytest.raises(ValueError):
        modbus.read_only(True, bytes(7)+bytes([fc, 0, 0, 0, 1]))


@pytest.mark.skipif(os.getenv("WIRE_TEST") != "1", reason="local simulator ports required")
def test_wire(monkeypatch):
    tcp, udp = [], []
    guard = modbus.read_only
    sendto = socket.socket.sendto

    def trace(out, packet):
        if out:
            tcp.append(bytes(packet))
        return guard(out, packet)

    def inspect(sock, data, *args):
        if sock.getsockname()[1] == 47811:
            udp.append(bytes(data))
        return sendto(sock, data, *args)

    monkeypatch.setattr(modbus, "read_only", trace)
    monkeypatch.setattr(socket.socket, "sendto", inspect)
    meter = modbus.client()
    try:
        for p in (POINT, CONTACT, ENERGY)*5:
            assert modbus.sample(meter, p)["quality"] == "good"
    finally:
        meter.close()

    async def read():
        sensor = Temperature()
        try:
            for _ in range(5):
                assert await sensor.read() == 23.5
        finally:
            sensor.close()

    asyncio.run(read())
    print("Modbus", [d[7] for d in tcp], "BACnet", [d.hex() for d in udp])
    assert [d[7] for d in tcp] == [4, 2, 4]*5
    assert len(udp) == 5
    for d in udp:
        # Original-Unicast, local NPDU, unsegmented Confirmed-Request, ReadProperty
        assert d[:2] == bytes.fromhex("810a") and d[4:6] == bytes.fromhex("0104")
        assert d[6] & 0xfc == 0 and d[9] == 12


@pytest.mark.skipif(os.getenv("WIRE_TEST") != "1",reason="local simulator ports required")
def test_additional_sensor_frames(monkeypatch):
    from contracts import Sensor
    from gateway.collect import read
    tcp,udp=[],[]
    guard=modbus.read_only
    original=socket.socket.sendto

    def capture(out,packet):
        if out:
            tcp.append(bytes(packet))
        return guard(out,packet)

    def inspect(sock,data,*args):
        if sock.getsockname()[1]==47811:
            udp.append(bytes(data))
        return original(sock,data,*args)

    monkeypatch.setattr(modbus,"read_only",capture)
    monkeypatch.setattr(socket.socket,"sendto",inspect)

    async def check():
        sensor=Temperature()
        meter=modbus.client()
        spec=Sensor(point_id="mediaart.test.env.temp",name="모의 온도",source="modbus",
                    address=10,unit="degC",scale=0.1)
        try:
            assert (await read(spec,meter,sensor))[0]==235
            assert await sensor.discover()
            assert await sensor.read(2)==24.5
        finally:
            sensor.close()
            meter.close()
    asyncio.run(check())
    print("Additional requests", [d.hex() for d in tcp+udp])
    assert len(tcp)==1 and tcp[0][7:]==bytes.fromhex("04000a0001")
    assert len(udp)==2
    assert udp[0][:2]==bytes.fromhex("810a") and udp[0][6:8]==bytes.fromhex("1008")
    assert udp[1][:2]==bytes.fromhex("810a") and udp[1][6] & 0xfc==0 and udp[1][9]==12


@pytest.mark.skipif(os.getenv("WIRE_TEST") != "1",reason="local simulator ports required")
def test_fire_status_only(monkeypatch):
    from contracts import Sensor
    from gateway.collect import read
    packets=[]
    guard=modbus.read_only
    def capture(out,data):
        if out:
            packets.append(bytes(data))
        return guard(out,data)
    monkeypatch.setattr(modbus,"read_only",capture)
    async def inspect():
        meter=modbus.client()
        try:
            for addr,metric in [(1,"fire"),(2,"fire_fault")]:
                s=Sensor(point_id="mediaart.hall.safety."+metric,name=metric,source="contact",
                         address=addr,unit="bool",interval_s=1)
                raw,row=await read(s,meter,None)
                assert raw==int(os.getenv("DEMO_FIRE_STATE")==("fire" if addr==1 else "fault"))
        finally:
            meter.close()
    asyncio.run(inspect())
    assert [p[7:] for p in packets]==[bytes.fromhex("0200010001"),bytes.fromhex("0200020001")]

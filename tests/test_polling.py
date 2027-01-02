import asyncio
import json
from gateway.outbox import Outbox
import socketserver
import struct
import threading
import time
import unittest
from unittest.mock import Mock, patch

from gateway.edge import Edge
from gateway.polling import Rejected


def sensor(channel, unit=1, name=None, **spec):
    edge=dict(driver="modbus",channel=channel,device=unit,multiplier=1)
    edge.update(spec)
    return dict(point_id=name or f"demo.room.p.m{unit}_{channel}",seconds=1,edge=edge)


class Box:
    def __init__(self):
        self.samples=[]

    def add(self, readings):
        self.samples.extend(readings)

    add_individual=add


class Polling(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.edge=Edge(None,"gw-02",dict(modbus="127.0.0.1"))
        self.box=Box()

    def plan(self, rows):
        self.edge.sync(200,dict(inputs=rows),None,None)

    async def cycle(self):
        await self.edge.cycle(self.box)

    async def test_probe_waits_for_poll_and_does_not_save(self):
        start,release=threading.Event(),threading.Event()
        row=sensor(5)
        self.plan([row])
        def read(spec,count,cfg):
            start.set()
            release.wait(3)
            return [38]
        self.edge.read_words=Mock(side_effect=read)
        await self.edge.cycle(self.box,wait=False)
        try:
            self.assertTrue(await asyncio.to_thread(start.wait,1))
            self.edge.queue_probe(dict(id="test",expires=time.time()+20,**row))
            await self.edge.cycle(self.box,wait=False)
            self.assertIsNone(self.edge.probe_result())
            self.assertEqual(self.edge.read_words.call_count,1)
        finally:
            release.set()
            await self.edge.poller.reap(True)
        await self.cycle()
        self.assertEqual(self.edge.read_words.call_count,2)
        self.assertEqual(self.edge.probe_result()["words"],[38])
        self.assertEqual(len(self.box.samples),1)

    async def test_probe_rejects_stale_or_unknown_read(self):
        row=sensor(5)
        self.plan([row])
        self.edge.read_words=Mock(return_value=[5])
        self.edge.poller.plan=self.edge.plan
        self.edge.due[row["point_id"]]=time.monotonic()+60
        self.edge.queue_probe(dict(id="test",expires=time.time()-1,**row))
        await self.cycle()
        self.assertIsNone(self.edge.probe_result())
        self.edge.queue_probe(dict(id="test",expires=time.time()+20,point_id=row["point_id"],
                                   edge=dict(row["edge"],channel=8)))
        await self.cycle()
        self.assertEqual(self.edge.probe_result()["code"],"changed")
        self.edge.read_words.assert_not_called()
        self.edge.queue_probe(dict(id="test",expires=time.time()+20,**row))
        self.edge.read_words.side_effect=Rejected("not allowed",2)
        await self.cycle()
        self.assertEqual(self.edge.probe_result()["exception"],2)
        self.assertFalse(self.edge.errors)
        self.assertFalse(self.box.samples)

    async def test_tcp_500_registers(self):
        requests=[]
        self.box=Outbox(":memory:","gw-02")
        self.addCleanup(self.box.db.close)
        sql=[]
        self.box.db.set_trace_callback(sql.append)
        class Meter(socketserver.StreamRequestHandler):
            def handle(self):
                req=self.rfile.read(12)
                start,n=struct.unpack(">HH",req[8:])
                requests.append((start,n))
                self.wfile.write(req[:4]+struct.pack(">HBBB",3+2*n,req[6],4,2*n)+
                                 struct.pack(">"+str(n)+"H",*range(start,start+n)))
        with socketserver.TCPServer(("127.0.0.1",0),Meter) as meter:
            t=threading.Thread(target=meter.serve_forever,args=(.01,),daemon=True)
            t.start()
            self.edge.config["modbus_port"]=meter.server_address[1]
            try:
                self.plan([sensor(n) for n in reversed(range(500))])
                await self.cycle()
            finally:
                await asyncio.to_thread(meter.shutdown)
                t.join()
        self.assertEqual(requests,[(0,125),(125,125),(250,125),(375,125)])
        saved=[json.loads(row[0]) for row in self.box.db.execute("SELECT body FROM pending ORDER BY rowid")]
        self.assertEqual([r["readings"][0]["value"] for r in saved],list(range(500)))
        self.assertEqual(len({r["message_id"] for r in saved}),500)
        self.assertEqual(sql.count("COMMIT"),4)
        self.assertEqual(self.edge.poller.stats()["merged"],496)

    async def test_types_gaps_due_and_quality(self):
        self.plan([sensor(0,data_type="int16",multiplier=.1),sensor(1,data_type="float32",byte_order="word"),
                   sensor(3,data_type="float32"),sensor(5),sensor(8)])
        self.edge.read_words=Mock(side_effect=[[65511,0,16828,0x7fc0,0,9],[33]])
        await self.cycle()
        await self.cycle()
        self.assertEqual([r["value"] for r in self.box.samples],[-2.5,23.5,None,9,33])
        self.assertEqual([c.args[1] for c in self.edge.read_words.call_args_list],[6,1])

    async def test_independent_io_while_blocked_and_revoked(self):
        start,release=threading.Event(),threading.Event()
        def read(spec,n,cfg):
            if spec.get("link")=="slow":
                start.set()
                release.wait(3)
            return [9]
        self.edge.config.update(mqtt="test",links={"slow":dict(driver="modbus",host="127.0.0.2",port=502)})
        self.edge.mqtt=Mock()
        self.edge.read_words=read
        self.plan([sensor(0,link="slow"),sensor(1),sensor(2,driver="mqtt",topic="larix/t")])
        try:
            await self.edge.cycle(self.box,wait=False)
            self.assertTrue(await asyncio.to_thread(start.wait,1))
            self.edge.events.put(("larix/t",b"17","stamp"))
            for _ in range(100):
                await self.edge.cycle(self.box,wait=False)
                if len(self.box.samples)==2:
                    break
                await asyncio.sleep(.005)
            self.assertCountEqual([r["value"] for r in self.box.samples],[9,17])
            self.edge.sync(403,None,None,None)
        finally:
            release.set()
            await self.edge.poller.reap(True)
        self.assertEqual(len(self.box.samples),2)

    async def test_one_bus_serializes_different_units_and_functions(self):
        active=peak=0
        calls=[]
        def read(s,n,cfg):
            nonlocal active,peak
            active+=1
            peak=max(active,peak)
            calls.append((s["device"],s["function"],n))
            time.sleep(.01)
            active-=1
            return [0]*n
        self.edge.config.update(links={k:dict(driver="rtu",path="/dev/ttyUSB0") for k in ["a","b"]})
        self.edge.read_words=read
        self.plan([sensor(i,unit,driver="rtu",link=link,function=fc)
                   for i,(unit,link,fc) in enumerate([(1,"a",3),(1,"a",4),(2,"b",4),(2,"b",4)])])
        await self.cycle()
        self.assertEqual(peak,1)
        self.assertEqual(calls,[(1,3,1),(1,4,1),(2,4,2)])

    async def test_refused_range_falls_back_and_remembers(self):
        self.edge.read_words=Mock(side_effect=[Rejected(),[5],[7],[6],[8]])
        self.plan([sensor(0),sensor(1)])
        await self.cycle()
        self.edge.due.clear()
        await self.cycle()
        self.assertEqual([r["value"] for r in self.box.samples],[5,7,6,8])
        self.assertEqual(self.edge.poller.fallbacks,1)
        self.assertEqual([c.args[1] for c in self.edge.read_words.call_args_list],[2,1,1,1,1])

    async def test_backoff_per_unit_and_recovery(self):
        calls=[]
        def read(s,n,cfg):
            calls.append(s["device"])
            if s["device"]==1 and calls.count(1)<=2:
                raise TimeoutError()
            return [5]
        self.edge.read_words=read
        self.plan([sensor(0),sensor(0,2)])
        clock=time.monotonic()
        with patch("gateway.polling.time",Mock(monotonic=lambda:clock)),patch("gateway.edge.time",Mock(monotonic=lambda:clock)):
            for offset in (0,1,1,1,3,1):
                clock+=offset
                await self.cycle()
        self.assertEqual(calls,[1,2,2,1,2,2,1,2,1,2])
        self.assertFalse(self.edge.errors)
        self.assertFalse(self.edge.poller.failures)

    async def test_repeated_loss_isolates_only_one_unit(self):
        failed=0
        def read(spec,count,cfg):
            nonlocal failed
            if spec["device"]==1:
                failed+=1
                if failed<=6:
                    raise TimeoutError()
            return [1]
        self.edge.read_words=read
        self.plan([sensor(1),sensor(1,2)])
        clock=time.monotonic()
        with patch("gateway.polling.time",Mock(monotonic=lambda:clock)),patch("gateway.edge.time",Mock(monotonic=lambda:clock)):
            for step in (0,2,4,8,16,32,299):
                if step==299:
                    self.plan([sensor(1),sensor(1,2),sensor(1,3)])
                clock+=step
                await self.cycle()
            self.assertEqual(failed,6)
            self.assertEqual(self.edge.recovery()["isolated"],1)
            self.assertEqual(self.box.samples[-1]["quality"],"good")
            clock+=1
            await self.cycle()
            self.assertEqual(failed,7)
            self.assertEqual(self.edge.recovery()["isolated"],0)
            self.assertEqual(self.edge.recovery()["restored"],1)

            self.assertEqual(self.edge.recovery()["verified"],1)

    async def test_isolated_unit_invalid_float_is_not_verified(self):
        point=sensor(1,data_type="float32")
        self.plan([point])
        self.edge.read_words=Mock(side_effect=[TimeoutError()]*6+[[0x7fc0,0]])
        clock=time.monotonic()
        with patch("gateway.polling.time",Mock(monotonic=lambda:clock)),patch("gateway.edge.time",Mock(monotonic=lambda:clock)):
            for delta in (0,2,4,8,16,32,300):
                clock+=delta
                await self.cycle()
        self.assertEqual(self.box.samples[-1]["quality"],"comm_error")
        self.assertEqual(self.edge.recovery()["verified"],0)
        self.assertEqual(self.edge.recovery()["discarded"],1)

    async def test_long_period_retry_then_restore_interval(self):
        point=dict(sensor(1),seconds=3600)
        self.plan([point])
        self.edge.read_words=Mock(side_effect=[TimeoutError(),[0]])
        clock=time.monotonic()
        self.edge.deadline=clock+9000
        with patch("gateway.polling.time",Mock(monotonic=lambda:clock)),patch("gateway.edge.time",Mock(monotonic=lambda:clock)):
            await self.cycle()
            clock+=299
            await self.cycle()
            self.assertEqual(self.edge.read_words.call_count,1)
            clock+=1
            await self.cycle()
            self.assertEqual(self.box.samples[-1]["value"],0)
            self.assertEqual(self.edge.due[point["point_id"]],clock+3600)
            self.assertEqual(self.edge.recovery()["verified"],0)

    async def test_lease_uses_request_time_and_stops_without_renewal(self):
        self.edge.config["ha_peer"]="gw-03"
        self.edge.read_words=Mock(return_value=[25])
        clock=time.monotonic()
        self.edge.request_at=clock
        reply=dict(inputs=[sensor(1)],ha=dict(role="active",generation="first",main="gw-02"))
        with patch("gateway.edge.time",Mock(monotonic=lambda:clock)),patch("gateway.polling.time",Mock(monotonic=lambda:clock)):
            clock+=9
            self.edge.sync(200,reply,None,None)
            await self.cycle()
            self.assertEqual(self.box.samples[0]["_generation"],"first")
            clock+=21
            self.edge.sync(0,None,None,None)
            await self.cycle()
            self.assertEqual(self.edge.read_words.call_count,1)
            self.edge.request_at=clock
            self.edge.sync(200,dict(reply,ha=dict(role="standby",main="gw-02")),None,None)
            await self.cycle()
            self.assertFalse(self.edge.plan)
            self.assertEqual(self.edge.read_words.call_count,1)

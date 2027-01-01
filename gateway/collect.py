import uuid
from pathlib import Path
from contracts import Sensor, Snapshot, defaults
from transport import CONFIG
import asyncio
import csv
import json
import logging
import math
import os
import shutil
import sqlite3
import time

from gateway.drivers.bacnet import Temperature
from gateway.drivers.modbus import client, sample
from gateway.remote import Agent
from gateway.outbox import Outbox, accept_ack, utc
from transport import ACK, GATEWAY, POINT, CONTACT, TEMP, ENERGY, STATUS, start

STATE = Path(os.getenv("GATEWAY_STATE","state"))
DEMO = {POINT: ("modbus_input", "kW"), CONTACT: ("modbus_contact", "bool"),
        TEMP: ("bacnet", "degC"), ENERGY: ("modbus_counter", "kWh")}


def settings(path):
    result = {}
    with open(path, encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream)
        if rows.fieldnames != ["point_id", "driver", "unit", "interval_s"]:
            raise ValueError("1행: 포인트 목록 열 이름 오류")
        for row in rows:
            point = row["point_id"]
            try:
                if point in result:
                    raise ValueError("포인트 중복")
                if DEMO.get(point) != (row["driver"], row["unit"]):
                    raise ValueError("모의 포인트, 드라이버 또는 단위 오류")
                interval = int(row["interval_s"] or "0")
                if not 1 <= interval <= (1 if point == CONTACT else 3600):
                    raise ValueError("수집 주기 오류")
                result[point] = interval
            except ValueError as exc:
                raise ValueError(f"{rows.line_num}행: {exc}") from exc
    if not result:
        raise ValueError("수집할 포인트 없음")
    return result


async def read(spec, meter, bac):
    ts = utc()
    if spec.source == "bacnet":
        raw = await bac.read(spec.address)
    elif spec.source=="contact":
        result=await asyncio.to_thread(meter.read_discrete_inputs,spec.address,count=1,device_id=1)
        if result.isError() or not result.bits:
            raise OSError("접점 통신 실패")
        raw=int(result.bits[0])
    elif spec.point_id in DEMO:
        row = await asyncio.to_thread(sample, meter, spec.point_id)
        if row["value"] is None:
            raise OSError("장치 통신 실패")
        raw = row["value"]/spec.scale
    else:
        response = await asyncio.to_thread(meter.read_input_registers, spec.address,
                                           count=1,device_id=1)
        if response.isError() or not response.registers:
            raise OSError("장치 통신 실패")
        raw = response.registers[0]
    value = raw * spec.scale
    if not math.isfinite(value):
        raise ValueError("유효하지 않은 값")
    bad = ((spec.low is not None and value < spec.low) or
           (spec.high is not None and value > spec.high))
    return raw, dict(point_id=spec.point_id,ts=ts,value=value,
                     quality="out_of_range" if bad else "good")


async def collect(spec, outbox, devices, bac):
    point, interval = spec.point_id, spec.interval_s
    sensor = None if spec.source == "bacnet" else client()
    previous = None
    sent = failures = 0
    try:
        while True:
            tick = time.monotonic()
            ts = utc()
            try:
                _, row = await read(spec,sensor,bac)
            except Exception:
                logging.exception("수집 실패 %s", point)
                row = dict(point_id=point, ts=ts, value=None, quality="comm_error")
            failures = failures + 1 if row["quality"] == "comm_error" else 0
            devices[point] = dict(ts=ts, quality=row["quality"], failures=failures)
            current = row["quality"], row["value"]
            if spec.source != "contact" or current != previous or tick - sent >= 10:
                while True:
                    try:
                        outbox.add([row])
                        break
                    except sqlite3.OperationalError:
                        logging.exception("저장 실패, 미전송 자료 유지 및 재시도")
                        await asyncio.sleep(1)
                sent, previous = tick, current
            delay = interval if not failures else min(60, interval * 2**min(6, failures))
            await asyncio.sleep(max(0, tick + delay - time.monotonic()))
    finally:
        if sensor:
            sensor.close()


async def report(box, mqtt, devices, agent, wake):
    started = time.monotonic()
    while True:
        if not mqtt.is_connected():
            agent.log("offline")
            await asyncio.sleep(0.25)
            continue
        agent.log("online")
        free = shutil.disk_usage(STATE).free
        body = dict(gateway_id=GATEWAY, sent_at=utc(), uptime_s=int(time.monotonic()-started),
                    free_bytes=free, devices=devices, remote=agent.status(), **box.stats(),
                    low_disk=free < 2*1024**3)
        if body["low_disk"]:
            logging.warning("남은 용량 2 GiB 미만")
        mqtt.publish(STATUS, json.dumps(body), qos=1)
        try:
            await asyncio.wait_for(wake.wait(),agent.period)
        except asyncio.TimeoutError:
            pass
        wake.clear()


async def sender(path, mqtt, replies):
    # Keep SQLite delivery and blocking acknowledgement waits off the sampling loop.
    def open_box():
        box = Outbox(path)
        box.replies = replies
        return box

    from concurrent.futures import ThreadPoolExecutor
    loop = asyncio.get_running_loop()
    with ThreadPoolExecutor(max_workers=1) as worker:
        box = await loop.run_in_executor(worker, open_box)
        try:
            while True:
                try:
                    if not await loop.run_in_executor(worker, box.deliver, mqtt):
                        await asyncio.sleep(0.1 if mqtt.is_connected() else 1)
                except sqlite3.OperationalError:
                    logging.exception("대기열 접근 실패, 저장된 원본으로 재시도")
                    await asyncio.sleep(2)
        finally:
            await loop.run_in_executor(worker, box.db.close)


async def configure(updates, mqtt, box, devices, bac, agent, wake):
    path = STATE/"active.json"
    tasks = {}
    version = 0

    async def apply(snapshot):
        nonlocal version
        if snapshot.revision < version:
            raise ValueError("이전 버전")
        desired = {s.point_id:s for s in snapshot.sensors}
        if len(desired)!=len(snapshot.sensors):
            raise ValueError("중복 포인트")
        pending = path.with_suffix(".tmp")
        pending.write_text(snapshot.model_dump_json())
        pending.replace(path)
        for pid,(spec,task) in list(tasks.items()):
            if desired.get(pid)!=spec or task.done():
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)
                del tasks[pid]
                devices.pop(pid,None)
        for pid,spec in desired.items():
            if pid not in tasks:
                tasks[pid]=(spec,asyncio.create_task(collect(spec,box,devices,bac)))
        version = snapshot.revision

    try:
        if path.exists():
            await apply(Snapshot.model_validate_json(path.read_text()))
        elif os.getenv("WAIT_FOR_CONFIG")!="yes":
            initial=settings(os.getenv("POINTS","gateway/points.csv"))
            for spec in defaults():
                if spec.point_id in initial:
                    spec.interval_s=initial[spec.point_id]
                    tasks[spec.point_id]=(spec,asyncio.create_task(collect(spec,box,devices,bac)))
        while True:
            payload=await updates.get()
            feedback={"request_id":"config","ok":False}
            try:
                data=json.loads(payload)
                if "agent_task" in data:
                    if agent.apply(data["agent_task"]):
                        wake.set()
                    continue
                if "request_id" in data:
                    feedback["request_id"]=str(uuid.UUID(data["request_id"]))
                    if not 0 < data["expires"]-time.time() <= 15:
                        continue
                    if set(data)=={"request_id","expires","discover"} and data["discover"] is True:
                        feedback["devices"]=await bac.discover()
                    elif set(data)=={"request_id","expires","probe"}:
                        spec=Sensor.model_validate(data["probe"])
                        meter=client()
                        try:
                            raw,row=await read(spec,meter,bac)
                            feedback.update(raw=raw,reading=row)
                        finally:
                            meter.close()
                    else:
                        raise ValueError("설정 형식")
                else:
                    await apply(Snapshot.model_validate(data))
                feedback["ok"]=True
            except Exception:
                logging.exception("수집 설정 또는 시험 읽기 실패")
                feedback["error"]="설정 또는 장비 통신을 확인하세요"
            feedback.update(gateway_id=GATEWAY,revision=version,sent_at=utc())
            mqtt.publish(STATUS,json.dumps(feedback),qos=1)
    finally:
        for spec,task in tasks.values():
            task.cancel()


async def run():
    loop=asyncio.get_running_loop()
    updates=asyncio.Queue()
    devices={}
    path=STATE/"outbox.db"
    box=Outbox(path)
    agent=Agent(STATE,GATEWAY)
    wake=asyncio.Event()
    bac=Temperature()

    def receive(c,u,m):
        if m.topic==ACK:
            box.replies.put(m.payload)
        elif m.topic==CONFIG:
            loop.call_soon_threadsafe(updates.put_nowait,m.payload)

    mqtt=start(GATEWAY,(ACK,CONFIG),receive)
    try:
        await asyncio.gather(sender(path,mqtt,box.replies),report(box,mqtt,devices,agent,wake),
                             configure(updates,mqtt,box,devices,bac,agent,wake))
    finally:
        bac.close()
        mqtt.disconnect()
        mqtt.loop_stop()
        box.db.close()


if __name__ == "__main__":
    asyncio.run(run())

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
from gateway.outbox import Outbox, accept_ack, utc
from transport import ACK, GATEWAY, POINT, CONTACT, TEMP, ENERGY, STATUS, start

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


async def collect(point, interval, outbox, devices):
    sensor = None
    previous = None
    sent = failures = 0
    try:
        while True:
            tick = time.monotonic()
            ts = utc()
            try:
                if point == TEMP:
                    sensor = sensor or Temperature()
                    value = await sensor.read()
                    if not math.isfinite(value):
                        raise ValueError("유효하지 않은 온도")
                    row = dict(point_id=point, ts=ts, value=value, quality="good")
                else:
                    sensor = sensor or client()
                    row = await asyncio.to_thread(sample, sensor, point)
            except Exception:
                logging.exception("수집 실패 %s", point)
                row = dict(point_id=point, ts=ts, value=None, quality="comm_error")
            failures = failures + 1 if row["quality"] == "comm_error" else 0
            devices[point] = dict(ts=ts, quality=row["quality"], failures=failures)
            current = row["quality"], row["value"]
            if point != CONTACT or current != previous or tick - sent >= 10:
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


async def report(box, mqtt, devices):
    started = time.monotonic()
    while True:
        if not mqtt.is_connected():
            await asyncio.sleep(0.25)
            continue
        free = shutil.disk_usage("state").free
        body = dict(gateway_id=GATEWAY, sent_at=utc(), uptime_s=int(time.monotonic()-started),
                    free_bytes=free, pending=box.count(), devices=devices,
                    low_disk=free < 2*1024**3)
        if body["low_disk"]:
            logging.warning("남은 용량 2 GiB 미만")
        mqtt.publish(STATUS, json.dumps(body), qos=1)
        await asyncio.sleep(60)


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
                if not await loop.run_in_executor(worker, box.deliver, mqtt):
                    await asyncio.sleep(0.05)
        finally:
            await loop.run_in_executor(worker, box.db.close)


async def run():
    points = settings(os.getenv("POINTS", "gateway/points.csv"))
    devices = {p: {"quality": "starting"} for p in points}
    path = "state/outbox.db"
    box = Outbox(path)
    mqtt = start(GATEWAY, ACK, lambda c, u, m: box.replies.put(m.payload))
    try:
        await asyncio.gather(sender(path, mqtt, box.replies), report(box, mqtt, devices),
                             *(collect(p, t, box, devices) for p, t in points.items()))
    finally:
        mqtt.disconnect()
        mqtt.loop_stop()
        box.db.close()


if __name__ == "__main__":
    asyncio.run(run())

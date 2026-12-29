import hmac
import os
from datetime import timedelta, timezone
from typing import Literal

from fastapi import APIRouter, HTTPException, Security
from fastapi.security import APIKeyHeader
from pydantic import AwareDatetime

from server.ingest import connect
from server.rollups import PERIOD, UNIT, floor
from transport import ENERGY, POINT, SITE

key_header = APIKeyHeader(name="X-API-Key", auto_error=False)
STEPS = {"15m": 900, "1h": 3600, "1d": 86400}


def require_key(key: str | None = Security(key_header)):
    keys = os.getenv("READ_API_KEYS", "").split(",")
    if not key or not any(k and hmac.compare_digest(key.encode(), k.encode()) for k in keys):
        raise HTTPException(401, "유효한 연동 키가 필요합니다")


def metadata(point_id):
    if point_id in PERIOD:
        return PERIOD[point_id],UNIT[point_id]
    with connect() as db:
        row=db.execute("SELECT spec FROM points WHERE site_id=%s AND point_id=%s",
                       (SITE,point_id)).fetchone()
    if not row:
        raise HTTPException(404,"등록되지 않은 포인트")
    return row["spec"]["interval_s"],row["spec"]["unit"]


def validate(point_id, start, end):
    if end <= start or end-start > timedelta(days=2200):
        raise HTTPException(422, "시작과 종료 시각을 확인하세요. 최대 2,200일입니다.")


def label(ts):
    return ts.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def aggregate(point_id, start, end, interval):
    validate(point_id,start,end)
    seconds = STEPS[interval]
    lo = floor(start,seconds)
    hi = floor(end-timedelta(microseconds=1),seconds)+timedelta(seconds=seconds)
    count = (hi-lo)//timedelta(seconds=seconds)
    if count > 5000:
        raise HTTPException(422, "집계 구간이 5,000개를 넘습니다. 더 큰 단위를 선택하세요.")
    period,unit=metadata(point_id)
    expected = max(1,seconds // period)
    with connect() as db:
        rows = db.execute(f"SELECT * FROM readings_{interval} WHERE site_id=%s AND point_id=%s "
                          "AND bucket>=%s AND bucket<%s", (SITE,point_id,lo,hi)).fetchall()
    lookup = {r["bucket"]:r for r in rows}
    output = []
    received = 0
    for i in range(count):
        ts = lo + timedelta(seconds=i*seconds)
        r = lookup.get(ts)
        n = r["n"] if r else 0
        slots = min(r["slots"], expected) if r else 0
        received += slots
        coverage = slots/expected
        if point_id == ENERGY:
            value = r["usage_sum"] if (r and slots == expected and
                     r["valid_deltas"] == expected and n == expected) else None
        else:
            value = r["total"]/n if n else None
        output.append(dict(ts=label(ts), value=value, valid_count=n, expected=expected,
                           minimum=r["minimum"] if r else None, maximum=r["maximum"] if r else None,
                           coverage=coverage, corrected=bool(r and r["corrected"]), comparable=value is not None and coverage>=0.8))
    return dict(site_id=SITE,point_id=point_id,unit=unit,interval=interval,
                from_ts=label(lo),to_ts=label(hi),simulated=True,
                statistic="usage" if point_id==ENERGY else "mean",
                missing_ratio=1-received/(expected*count),readings=output)


router = APIRouter()


@router.get("/aggregates")
def aggregates(start: AwareDatetime, end: AwareDatetime, point_id: str = POINT,
               interval: Literal["15m","1h","1d"]="1d"):
    """한국 시간의 완전한 버킷 경계로 바깥쪽 반올림. 종료 시각 제외."""
    return aggregate(point_id, start, end, interval)


@router.get("/trends")
def trends(start: AwareDatetime, end: AwareDatetime, point_id: str = POINT):
    """1시간 이하는 원본, 이후에는 기간에 따라 15분·시간·일 집계."""
    validate(point_id,start,end)
    duration = (end-start).total_seconds()
    if duration > 3600:
        unit = "15m" if duration<=7*86400 else "1h" if duration<=90*86400 else "1d"
        return aggregate(point_id,start,end,unit)
    with connect() as db:
        rows = db.execute("SELECT ts,value,quality,raw_value,raw_quality,corrected FROM effective_readings WHERE site_id=%s AND "
                          "point_id=%s AND ts>=%s AND ts<%s ORDER BY ts",
                          (SITE,point_id,start,end)).fetchall()
    period,unit = metadata(point_id)
    slots = {int(r["ts"].timestamp()//period) for r in rows if r["quality"]=="good"}
    expected = int((end-timedelta(microseconds=1)).timestamp()//period)-int(start.timestamp()//period)+1
    for r in rows:
        r["ts"] = label(r["ts"])
    return dict(site_id=SITE,point_id=point_id,unit=unit,interval="raw",
                statistic="reading",simulated=True,missing_ratio=1-len(slots)/expected,readings=rows)


@router.get("/meter-events")
def events(start: AwareDatetime, end: AwareDatetime):
    validate(ENERGY,start,end)
    with connect() as db:
        rows = db.execute("SELECT ts,previous,current_value,reason FROM meter_events "
                          "WHERE site_id=%s AND point_id=%s AND ts>=%s AND ts<%s "
                          "ORDER BY ts DESC LIMIT 1001",(SITE,ENERGY,start,end)).fetchall()
    return dict(point_id=ENERGY,events=rows[:1000],truncated=len(rows)>1000)

"""One transactional rollup worker for the demo site. All buckets use KST."""
from server import ops
import asyncio
import logging
from datetime import datetime, timedelta, timezone

from transport import CONTACT, ENERGY, POINT, SITE, TEMP

KST = timezone(timedelta(hours=9))
STEP = timedelta(minutes=15)
PERIOD = {POINT: 1, TEMP: 2, CONTACT: 60, ENERGY: 60}
UNIT = {POINT: "kW", TEMP: "°C", CONTACT: "bool", ENERGY: "kWh"}


def floor(ts, seconds):
    local = ts.astimezone(KST)
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight + timedelta(seconds=((local-midnight).seconds // seconds)*seconds)


def enqueue(db, readings):
    # A late counter reading also changes the delta at its successor.
    slots = set()
    for r in readings:
        bucket = floor(r.ts, 900)
        slots.add(bucket)
        if r.point_id == ENERGY:
            slots.add(bucket+STEP)
    db.execute("INSERT INTO rollup_jobs(site_id,bucket) SELECT %s,unnest(%s::timestamptz[])",
               (SITE, sorted(slots)))


def replace_meter(db, ts, old_serial, new_serial, last_value, first_value):
    if not ts.tzinfo or not old_serial or not new_serial or old_serial == new_serial:
        raise ValueError("교체 시각과 기기 번호를 확인하세요")
    db.execute("INSERT INTO meter_replacements VALUES (%s,%s,%s,%s,%s,%s,%s)",
               (SITE, ENERGY, ts, old_serial, new_serial, last_value, first_value))
    bucket = floor(ts, 900)
    db.execute("INSERT INTO rollup_jobs(site_id,bucket) VALUES (%s,%s),(%s,%s)",
               (SITE, bucket, SITE, bucket+STEP))


# A delta is attributed to the END of its interval. Never bridge a missing slot.
QUARTERS = """
WITH source AS (
    SELECT point_id,ts,value,quality,corrected,
        date_bin('15 minutes',ts,timestamptz '2000-01-01 00:00:00+09') AS bucket,
        CASE point_id WHEN %(power)s THEN 1 WHEN %(temp)s THEN 2
          WHEN %(energy)s THEN 60 ELSE coalesce((SELECT (c.spec->>'interval_s')::int
             FROM point_configs c WHERE c.site_id=e.site_id AND c.point_id=e.point_id
             AND c.effective_at<=e.ts AND c.spec->>'source'!='contact'
             ORDER BY effective_at DESC,revision DESC LIMIT 1),60) END AS period
    FROM effective_readings e WHERE site_id=%(site)s AND ts >= %(start)s AND ts < %(stop)s
), counters AS (
    SELECT ts,value,quality,corrected OR coalesce(lag(corrected) OVER w,false) AS marked,lag(ts) OVER w AS prev_ts,lag(value) OVER w AS prev,
           lag(quality) OVER w AS prev_quality
    FROM effective_readings e WHERE site_id=%(site)s AND point_id=%(energy)s
        AND ts >= %(start)s - interval '2 minutes' AND ts < %(stop)s
    WINDOW w AS (ORDER BY ts)
), changes AS (
    SELECT ts,prev, value,marked,
      CASE WHEN quality!='good' THEN 'bad_quality'
           WHEN prev_ts IS NULL OR prev_quality!='good' THEN 'no_baseline'
           WHEN EXISTS (SELECT 1 FROM meter_replacements m WHERE m.site_id=%(site)s
              AND m.point_id=%(energy)s AND m.replaced_at>prev_ts AND m.replaced_at<=c.ts)
              THEN 'replacement'
           WHEN value<prev THEN 'reset'
           WHEN ts-prev_ts NOT BETWEEN interval '30 seconds' AND interval '90 seconds'
              THEN 'gap'
      END AS reason
    FROM counters c WHERE ts >= %(start)s
), issues AS (
    INSERT INTO meter_events
    SELECT %(site)s,%(energy)s,ts,prev,value,reason FROM changes
    WHERE reason IS NOT NULL
)
INSERT INTO readings_15m
SELECT %(site)s,s.point_id,s.bucket,
    count(*) FILTER(WHERE s.quality='good'),
    count(DISTINCT floor(extract(epoch FROM s.ts)/period)) FILTER(WHERE s.quality='good'),
    sum(s.value) FILTER(WHERE s.quality='good'),
    min(s.value) FILTER(WHERE s.quality='good'),
    max(s.value) FILTER(WHERE s.quality='good'),
    sum(c.value::numeric-c.prev::numeric) FILTER(WHERE c.reason IS NULL),
    count(c.ts) FILTER(WHERE c.reason IS NULL), bool_or(s.corrected OR coalesce(c.marked,false))
FROM source s LEFT JOIN changes c ON s.point_id=%(energy)s AND s.ts=c.ts
GROUP BY s.point_id,s.bucket
"""


def refresh(db, start, stop):
    args = dict(site=SITE, power=POINT, temp=TEMP, energy=ENERGY, start=start, stop=stop)
    db.execute("DELETE FROM meter_events WHERE site_id=%s AND ts>=%s AND ts<%s",
               (SITE,start,stop))
    db.execute("DELETE FROM readings_15m WHERE site_id=%s AND bucket>=%s AND bucket<%s",
               (SITE,start,stop))
    db.execute(QUARTERS, args)
    for src, dst, seconds in [('readings_15m','readings_1h',3600),
                              ('readings_1h','readings_1d',86400)]:
        lo = floor(start, seconds)
        hi = floor(stop-timedelta(microseconds=1), seconds)+timedelta(seconds=seconds)
        db.execute(f"DELETE FROM {dst} WHERE site_id=%s AND bucket>=%s AND bucket<%s",
                   (SITE, lo, hi))
        db.execute(f"""
            INSERT INTO {dst}
            SELECT site_id,point_id,date_bin(interval '{seconds} seconds',bucket,
                timestamptz '2000-01-01 00:00:00+09') AS bin,
                sum(n),sum(slots),sum(total),min(minimum),max(maximum),
                sum(usage_sum),sum(valid_deltas),bool_or(corrected)
            FROM {src} WHERE site_id=%s AND bucket>=%s AND bucket<%s
            GROUP BY site_id,point_id,bin""", (SITE, lo, hi))


def cleanup(db, now):
    # Whole KST days only. Keep one extra day of raw values for counter boundaries.
    midnight = floor(now, 86400)
    for table, col, years in [('readings','ts',1),('readings_15m','bucket',3),
                              ('readings_1h','bucket',6),('readings_1d','bucket',6)]:
        db.execute(f"DELETE FROM {table} WHERE site_id=%s AND {col} < "
                   "(%s AT TIME ZONE 'Asia/Seoul' - make_interval(years=>%s,days=>%s)) "
                   "AT TIME ZONE 'Asia/Seoul'", (SITE, midnight, years, int(years==1)))
    db.execute("UPDATE maintenance_state SET last_cleanup=%s WHERE site_id=%s",
               (midnight.date(), SITE))


def process():
    from server.ingest import connect
    with connect() as db:
        state = db.execute("SELECT last_cleanup, ((last_cleanup::timestamp - interval '1 year') AT TIME ZONE 'Asia/Seoul') AS raw_floor "
                           "FROM maintenance_state WHERE site_id=%s "
                           "FOR UPDATE SKIP LOCKED", (SITE,)).fetchone()
        if not state:
            return False
        jobs = db.execute("""
          DELETE FROM rollup_jobs WHERE id IN
          (SELECT id FROM rollup_jobs WHERE site_id=%s ORDER BY id LIMIT 2048)
          RETURNING bucket""", (SITE,)).fetchall()
        intervals = []
        for bucket in sorted({r['bucket'] for r in jobs}):
            # Expired raw rows can no longer reconstruct a historical rollup.
            if state["raw_floor"] and bucket < state["raw_floor"]:
                continue
            if intervals and intervals[-1][1] == bucket:
                intervals[-1][1] += STEP
            else:
                intervals.append([bucket,bucket+STEP])
        for start, stop in intervals:
            refresh(db, start, stop)
        now = datetime.now(KST)
        if state['last_cleanup'] != now.date() and not db.execute(
                "SELECT 1 FROM rollup_jobs WHERE site_id=%s LIMIT 1", (SITE,)).fetchone():
            cleanup(db, now)
        return len(jobs) == 2048


async def worker():
    while True:
        try:
            busy = await asyncio.to_thread(process)
            ops.beat("rollups")
        except Exception:
            logging.exception("집계 실패. 다음 주기에 다시 시도합니다.")
            busy = False
        await asyncio.sleep(0.1 if busy else 5)

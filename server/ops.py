"""Independent progress checks and local console access for the single-site stack."""
import asyncio
import base64
import binascii
from datetime import datetime, timezone
import hashlib
import hmac
import logging
import os
from pathlib import Path
import re
import shutil
import ssl
import time

from fastapi.responses import JSONResponse, Response

from server.ingest import connect
from transport import SITE

LABELS={
    "collection":"수집 자료가 도착하지 않습니다",
    "storage":"데이터베이스 저장 확인 실패",
    "rules":"알림 규칙 분석이 멈췄습니다",
    "quality":"데이터 품질 분석이 멈췄습니다",
    "rollups":"집계 처리가 멈췄습니다",
    "delivery":"알림 발송 처리를 확인하세요",
    "clock":"게이트웨이 보고 시각 차이가 5초를 넘습니다",
    "space":"저장 공간이 2 GiB 미만입니다",
    "certificate":"인증서 만료가 30일 이내이거나 확인할 수 없습니다",
    "backup":"최근 26시간 동안 백업을 확인하지 못했습니다",
}
started=time.monotonic()
progress={}
latest=None


def beat(service):
    progress[service]=time.monotonic()


def status():
    if latest is None or time.monotonic()-latest[0]>35:
        return {"ok":False,"problems":["monitor"]}
    return {"ok":not latest[1],"problems":latest[1]}


def health():
    info=status()
    return JSONResponse(info,status_code=200 if info["ok"] else 503,headers={"Cache-Control":"no-store"})


def certificate_due(path, now):
    try:
        # Read only the leaf. A TLS trust store can contain unrelated CA certificates.
        expiry=ssl._ssl._test_decode_cert(str(path))["notAfter"]
        return ssl.cert_time_to_seconds(expiry)-now<=30*86400
    except (AttributeError,ValueError,OSError,KeyError):
        return True


def checks(db,now,elapsed):
    problems={name for name,limit in (("rules",15),("quality",90),("rollups",60),("delivery",30))
              if time.monotonic()-progress.get(name,started)>limit}
    db.execute("""INSERT INTO platform_probe(site_id,checked_at) VALUES(%s,%s)
        ON CONFLICT(site_id) DO UPDATE SET checked_at=excluded.checked_at""",(SITE,now))
    row=db.execute("""SELECT body,received_at FROM gateway_status WHERE site_id=%s
                      ORDER BY received_at DESC LIMIT 1""",(SITE,)).fetchone()
    if row:
        if row["body"].get("low_disk"):
            problems.add("space")
        try:
            if abs((row["received_at"]-datetime.fromisoformat(row["body"]["sent_at"])).total_seconds())>5:
                problems.add("clock")
        except (KeyError,ValueError,TypeError):
            problems.add("clock")
    if db.execute("""SELECT 1 FROM alerts WHERE site_id=%s AND code='gateway'
                     AND recovered_at IS NULL""",(SITE,)).fetchone():
        problems.add("collection")
    if elapsed>=30:
        if not row or (now-row["received_at"]).total_seconds()>125:
            problems.add("collection")
        # A retained heartbeat alone cannot prove that readings are arriving.
        stale=db.execute("""SELECT count(*) AS total, bool_and(
            coalesce(last.ts,c.effective_at)<%s-greatest(20,3*CASE WHEN p.source='contact'
            THEN 10 ELSE (p.spec->>'interval_s')::int END)*interval '1 second') AS stopped
            FROM points p JOIN point_configs c USING(revision)
            LEFT JOIN LATERAL (SELECT ts FROM readings WHERE site_id=p.site_id
                AND point_id=p.point_id AND ts<=%s AND quality IN ('good','out_of_range')
                ORDER BY ts DESC LIMIT 1) last ON true
            WHERE p.site_id=%s AND p.state='operating'""",(now,now,SITE)).fetchone()
        if stale["total"] and stale["stopped"]:
            problems.add("collection")
    if db.execute("""SELECT 1 FROM notification_jobs WHERE
        (status='pending' AND due<now()-interval '2 minutes')
        OR (status='failed' AND due>now()-interval '1 hour') LIMIT 1""").fetchone():
        problems.add("delivery")
    if shutil.disk_usage(".").free<2*1024**3:
        problems.add("space")
    if certificate_due("certs/server.crt",now.timestamp()):
        problems.add("certificate")
    if os.getenv("BACKUP_MARKER"):
        file=Path(os.environ["BACKUP_MARKER"])
        if (not file.is_file() and elapsed>600) or (file.is_file() and now.timestamp()-file.stat().st_mtime>93600):
            problems.add("backup")
        if shutil.disk_usage(file.parent).free<2*1024**3:
            problems.add("space")
    return problems


def probe():
    global latest
    from server.rules import signal
    now=datetime.now(timezone.utc)
    elapsed=time.monotonic()-started
    with connect() as db:
        db.execute("SET LOCAL statement_timeout='7s'")
        problems=checks(db,now,elapsed)
        for name in LABELS:
            # The existing gateway watchdog owns the single incident for a lost connection.
            if name=="collection" and db.execute("""SELECT 1 FROM alerts WHERE site_id=%s
                    AND code='gateway' AND recovered_at IS NULL""",(SITE,)).fetchone():
                continue
            signal(db,"ops_"+name,"platform",name in problems,now,{"name":"플랫폼 감시"})
    latest=(time.monotonic(),sorted(problems))


async def watch():
    global latest
    while True:
        try:
            await asyncio.to_thread(probe)
        except Exception:
            latest=(time.monotonic(),["storage"])
            logging.exception("플랫폼 상태 확인 실패")
        await asyncio.sleep(5)


def login(header,audit,allow_scoped=False):
    from server.registry import log
    try:
        scheme,token=header.split()
        if scheme.lower()!="basic":
            return False
        user,key=base64.b64decode(token,validate=True).decode("ascii").split(":",1)
    except (ValueError,binascii.Error):
        return False
    if not key or not re.fullmatch(r"[A-Za-z0-9_.-]{1,50}",user):
        return False
    with connect() as db:
        valid=user=="bootstrap" and hmac.compare_digest(key,os.getenv("ADMIN_API_KEY",""))
        if not valid:
            row=db.execute("SELECT digest FROM console_users WHERE site_id=%s AND actor=%s AND enabled AND (facilities IS NULL OR %s)",
                           (SITE,user,allow_scoped)).fetchone()
            valid=bool(row and hmac.compare_digest(row["digest"],hashlib.sha256(key.encode()).hexdigest()))
        if audit or not valid:
            log(db,"*",user,"화면 로그인" if valid else "화면 인증 실패",{})
        return valid


async def protect(request,call_next):
    path=request.url.path
    if os.getenv("CONSOLE_LOGIN")=="yes" and path not in ("/healthz","/customer","/reader.js","/reader.css") and not path.startswith("/api/v1/"):
        if not await asyncio.to_thread(login,request.headers.get("authorization",""),path=="/",
                                       path in ("/","/index.html") or path.startswith("/assets/")):
            return Response(status_code=401,headers={"WWW-Authenticate":'Basic realm="IoT console"'})
    response=await call_next(request)
    response.headers["X-Content-Type-Options"]="nosniff"
    response.headers["X-Frame-Options"]="DENY"
    return response

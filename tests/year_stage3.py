"""Standalone 365-day fixture. Only run against a new, empty test database."""
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.request import Request, urlopen
from urllib.parse import urlencode
from urllib.error import HTTPError

from playwright.sync_api import sync_playwright
from server.ingest import connect
from server.rollups import KST, floor, refresh
from transport import ENERGY


def fixture():
    end = floor(datetime.now(KST),86400)
    start = end-timedelta(days=365)
    with connect() as db:
        db.execute(Path("db/init.sql").read_text())
        assert db.execute("SELECT count(*) AS n FROM readings").fetchone()["n"] == 0
        db.execute("""
            INSERT INTO readings(site_id,point_id,ts,message_id,value,quality)
            SELECT 'demo',%s,%s+i*interval '1 minute',gen_random_uuid(),
              (100000+i*20+(i/1440))::numeric/1000,'good'
            FROM generate_series(-1,525599) i""",(ENERGY,start))
        refresh(db,start,end)
        row = db.execute("SELECT count(*) AS n, sum(valid_deltas) AS deltas FROM readings_1d").fetchone()
        print(row)
        assert row==dict(n=365,deltas=525600)
    return start, end


def check(start,end):
    base = 'http://127.0.0.1:18083'
    query = urlencode(dict(point_id=ENERGY,start=start.isoformat(),end=end.isoformat()))
    url = base+'/api/v1/trends?'+query
    for _ in range(60):
        try:
            with urlopen(base+'/openapi.json') as r:
                assert json.load(r)['paths']['/api/v1/trends']['get']['security']
            break
        except OSError:
            time.sleep(.25)
    for headers in [{},{'X-API-Key':'invalid'}]:
        try:
            urlopen(Request(url,headers=headers))
            raise AssertionError("API accessible without key")
        except HTTPError as e:
            assert e.code==401
    for _ in range(3):
        t = time.perf_counter()
        with urlopen(Request(url,headers={'X-API-Key':os.environ["READ_API_KEYS"].split(',')[0]})) as response:
            result = json.load(response)
        elapsed = time.perf_counter()-t
        print(f"API {elapsed:.4f}s")
        assert result["missing_ratio"]==0 and result["interval"]=="1d"
        assert len(result["readings"])==365
        assert all(abs(float(r["value"])-(28.801 if i else 28.8))<1e-6
                   for i,r in enumerate(result["readings"]))
        assert elapsed<2
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(base)
        page.get_by_text("냉난방 전력 사용량").wait_for()
        for _ in range(3):
            page.get_by_role("button",name="15분별").click()
            page.locator('[data-rendered="1d"]').wait_for(state="detached")
            t = time.perf_counter()
            page.get_by_role("button",name="일별").click()
            page.locator('[data-rendered="1d"] canvas').wait_for(timeout=2000)
            page.get_by_text("사용량 확인 365 / 365구간",exact=False).wait_for(timeout=2000)
            page.evaluate("() => new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true))))")
            elapsed=time.perf_counter()-t
            print(f"Browser {elapsed:.4f}s")
            assert elapsed<2
        browser.close()


if __name__ == "__main__":
    assert os.environ.get("STAGE3_TEST")=="1" and os.environ.get("READ_API_KEYS")
    limits=fixture()
    server = subprocess.Popen([sys.executable,"-m","uvicorn","server.api:app","--port","18083"])
    try:
        check(*limits)
    finally:
        server.terminate()
        server.wait(10)

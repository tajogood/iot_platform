"""Use only a new, isolated demo database and stack. No real AI calls."""
import os
import json
from datetime import datetime,timedelta
from decimal import Decimal

import pytest
from fastapi import HTTPException
from playwright.sync_api import sync_playwright, expect

from server import advice as a
from server.ingest import connect
from server.rollups import KST, STEP, floor, refresh
from transport import SITE, POINT, ENERGY

pytestmark=pytest.mark.skipif(os.getenv("STAGE6_TEST")!="1",reason="disposable stage 6 demo only")
NOW=datetime.now(KST)
START=floor(NOW,86400)-timedelta(days=1)+timedelta(hours=10)
DAY=START.date()


@pytest.fixture(scope="module",autouse=True)
def example():
    with connect() as db:
        assert not db.execute("SELECT 1 FROM advices LIMIT 1").fetchone()
        assert not db.execute("SELECT 1 FROM advice_budget LIMIT 1").fetchone()
        assert not db.execute("SELECT 1 FROM readings WHERE ts<%s LIMIT 1",(START,)).fetchone()
        db.execute("UPDATE point_configs SET effective_at=%s WHERE point_id IN (%s,%s)",
                   (START-timedelta(days=1),POINT,ENERGY))
        db.execute("INSERT INTO calendars VALUES(%s,%s,'closed','09:00','18:00','test')",(SITE,DAY))
        db.execute("""INSERT INTO readings SELECT %s,%s,%s+i*interval '1 second',
            gen_random_uuid(),4,'good' FROM generate_series(0,1799) i""",(SITE,POINT,START))
        db.execute("""INSERT INTO readings SELECT %s,%s,%s+i*interval '1 minute',
            gen_random_uuid(),100+(i+1)*0.05,'good' FROM generate_series(-1,29) i""",(SITE,ENERGY,START))
        refresh(db,START,START+2*STEP)


def test_totals():
    result=a.read(DAY,None)
    item=result["advice"]
    assert result["usable_minutes"]==item["minutes"]==30
    assert Decimal(item["kwh"])==Decimal("1.50")
    assert Decimal(item["baseline"])==Decimal("0.25")
    assert Decimal(item["potential"])==Decimal("1.25")
    assert "estimated_won" not in item
    assert a.read(DAY,Decimal("150"))["advice"]["estimated_won"]==188


@pytest.mark.parametrize("sql",[
    "UPDATE readings_15m SET slots=719 WHERE slots=900 AND bucket=%s",
    "UPDATE readings_15m SET valid_deltas=14 WHERE slots=15 AND bucket=%s",
    "UPDATE calendars SET kind='event' WHERE day=(%s AT TIME ZONE 'Asia/Seoul')::date",
    "UPDATE point_configs SET state='maintenance' WHERE effective_at<%s",
    "UPDATE readings_15m SET total=0.5*n WHERE slots=900 AND bucket=%s",
])
def test_exclusions(sql):
    with connect() as db:
        db.execute(sql,(START,))
        assert not a.analyze(db,DAY,NOW)["advice"]
        db.rollback()


def test_threshold_and_revision():
    with connect() as db:
        original=a.analyze(db,DAY,NOW)["advice"]
        db.execute("UPDATE readings_15m SET slots=720,corrected=true WHERE bucket=%s AND slots=900",(START,))
        item=a.analyze(db,DAY,NOW)["advice"]
        assert item["periods"][0]["corrected"] and item["periods"][0]["coverage"]==0.8
        with pytest.raises(HTTPException) as err:
            a.snapshot(db,DAY,original["version"])
        assert err.value.status_code==409
        db.rollback()


@pytest.fixture
def ai(monkeypatch):
    for name in ("URL","MODEL","KEY"):
        monkeypatch.setenv("ADVICE_AI_"+name,"test")
    monkeypatch.setenv("ADVICE_MONTHLY_WON","50")
    monkeypatch.setenv("ADVICE_CALL_MAX_WON","50")
    with connect() as db:
        db.execute("DELETE FROM advice_budget WHERE site_id=%s AND month=%s",(SITE,NOW.date().replace(day=1)))
        db.execute("DELETE FROM advices WHERE site_id=%s AND day=%s",(SITE,DAY))
    yield a.Version(version=a.read(DAY,None)["advice"]["version"])
    with connect() as db:
        db.execute("DELETE FROM advice_budget WHERE site_id=%s AND month=%s",(SITE,NOW.date().replace(day=1)))
        db.execute("DELETE FROM advices WHERE site_id=%s AND day=%s",(SITE,DAY))


@pytest.mark.parametrize("wrong",["time","energy","unit","added","outage"])
def test_invalid_ai(ai,monkeypatch,wrong):
    def fake(values):
        assert set(values)=={"minutes","kwh","potential"}
        text=next(a.sentences(values))
        if wrong=="outage":
            raise TimeoutError()
        return {"time":text.replace("30분","300분"),"energy":text.replace(values["potential"],"99"),
                "unit":text.replace("kWh","kW"),"added":text+" 500원"}[wrong]
    monkeypatch.setattr(a,"generate",fake)
    before=a.read(DAY,None)["advice"]["sentence"]
    assert a.sentence(DAY,ai,"test")["source"]==("unavailable" if wrong=="outage" else "rejected")
    result=a.read(DAY,None)["advice"]
    assert result["sentence"]==before and result["source"]=="template"
    assert a.sentence(DAY,ai,"test")["source"]=="budget"


def test_valid_ai(ai,monkeypatch):
    monkeypatch.setattr(a,"generate",lambda values:list(a.sentences(values))[-1])
    assert a.sentence(DAY,ai,"test")["source"]=="ai"
    assert a.sentence(DAY,ai,"test")["source"]=="cached"
    assert a.read(DAY,None)["advice"]["source"]=="ai"


def test_ui():
    with sync_playwright() as p:
        browser=p.chromium.launch(executable_path=os.getenv("CHROMIUM") or None)
        page=browser.new_page(viewport={"width":390,"height":900})
        page.set_default_timeout(7000)
        page.goto("http://127.0.0.1:8000")
        page.locator("nav").get_by_text("절약 안내").click()
        expect(page.get_by_text("기본 안내")).to_be_visible()
        assert not page.get_by_text("추정 절감액").count()
        page.get_by_label("전력 단가").fill("150")
        page.get_by_text("사용량 분석").click()
        expect(page.get_by_text("추정 절감액 188원")).to_be_visible()
        page.get_by_label("작업자 ID").fill("tester")
        page.get_by_label("개인 키").fill(os.environ["ADMIN_API_KEY"])
        page.get_by_text("AI 문장 요청").click()
        expect(page.get_by_text("AI 연결이 꺼져 있습니다.")).to_be_visible()
        page.get_by_label("반영 여부").select_option("applied")
        page.get_by_label("검토 메모").fill("예약 확인")
        page.get_by_text("검토 저장").click()
        expect(page.get_by_text("검토 결과를 저장했습니다.")).to_be_visible()
        page.reload()
        page.locator("nav").get_by_text("절약 안내").click()
        expect(page.get_by_text("반영 · tester · 예약 확인")).to_be_visible()
        assert page.evaluate("document.body.scrollWidth<=innerWidth")
        browser.close()


def test_https_payload(ai,monkeypatch):
    sent=[]
    monkeypatch.setenv("ADVICE_AI_URL","https://example.invalid/chat/completions")
    class FakeConnection:
        status=200
        def request(self,method,path,body,headers):
            sent.append(json.loads(body))
        def getresponse(self):
            return self
        def read(self,size):
            values=json.loads(sent[0]["messages"][1]["content"])
            return json.dumps({"choices":[{"message":{"content":next(a.sentences(values))}}]}).encode()
        def close(self):
            pass
    monkeypatch.setattr(a.http.client,"HTTPSConnection",lambda *args,**kwargs:FakeConnection())
    assert a.sentence(DAY,ai,"operator-secret")["source"]=="ai"
    assert set(json.loads(sent[0]["messages"][1]["content"]))=={"minutes","kwh","potential"}
    for value in (POINT,ENERGY,"operator-secret",str(DAY)):
        assert value not in json.dumps(sent)


def test_budget_rollover():
    with connect() as db:
        assert not a.reserve(db,DAY,0,1)
        assert not a.reserve(db,DAY,100,0)
        assert a.reserve(db,DAY,100,60)
        assert not a.reserve(db,DAY,100,60)
        assert a.reserve(db,DAY+timedelta(days=32),100,60)
        db.rollback()


def test_roles():
    with sync_playwright() as p:
        check_roles(p.request.new_context())


def check_roles(requests):
    url="http://127.0.0.1:8000/api/v1/"
    headers={"X-Admin-Key":os.environ["ADMIN_API_KEY"],"X-Actor":"tester"}
    assert requests.get(url+"advices",params={"day":str(DAY)},timeout=5000).status==401
    data=requests.get(url+"advices",params={"day":str(DAY)},
                      headers={"X-API-Key":os.environ["READ_API_KEYS"]},timeout=5000).json()
    version=data["advice"]["version"]
    for role in ["viewer","operator"]:
        user=requests.post(url+"manage/accounts",data={"username":role,"role":role},
                           headers=headers,timeout=5000).json()
        scoped={"X-Admin-Key":user["key"],"X-Actor":role}
        path=url+"manage/advices/"+str(DAY)
        assert requests.post(path+"/sentence",headers=scoped,data={"version":version},timeout=5000).status==403
        result=requests.post(path+"/review",headers=scoped,timeout=5000,
                             data={"version":version,"decision":"deferred","note":"검토 예정"})
        assert result.status==(200 if role=="operator" else 403)

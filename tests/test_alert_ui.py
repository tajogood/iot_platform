import json
import os
from urllib.request import Request,urlopen
from urllib.error import HTTPError

import pytest
from playwright.sync_api import sync_playwright

pytestmark=pytest.mark.skipif(os.getenv("STAGE4_TEST")!="1",reason="isolated stage 4 demo only")
BASE="http://127.0.0.1:8000"


def get(path):
    with urlopen(Request(BASE+"/api/v1/"+path,headers={"X-API-Key":os.environ["READ_API_KEYS"]})) as r:
        return json.load(r)


def fill(page):
    page.get_by_label("작업자 ID").fill("facility-01")
    page.get_by_label("관리자 키").fill(os.environ["ADMIN_API_KEY"])


def test_alert_ui():
    with sync_playwright() as p:
        browser=p.chromium.launch()
        page=browser.new_page(viewport={"width":390,"height":920})
        page.goto(BASE)
        page.get_by_text("누수 신호가 감지됐습니다",exact=True).first.wait_for(timeout=18000)
        aid=next(r["id"] for r in get("alerts")["items"] if r["code"]=="leak")
        row=page.locator(f'[data-alert="{aid}"]')
        assert page.evaluate("document.body.scrollWidth<=innerWidth")
        for action,stage in [("담당자 확인","acknowledged"),("조치 기록","acted"),("종료","closed")]:
            row.get_by_role("button",name=action).click(timeout=15000)
            fill(page)
            page.get_by_label("기록할 내용").fill("모의 시험 "+stage)
            page.get_by_role("button",name="기록 저장").click()
            page.get_by_text("저장했습니다.",exact=True).wait_for(timeout=5000)
            assert get(f"alerts/{aid}")["stage"]==stage
        data=get(f"alerts/{aid}")
        assert data["recovered_at"] and data["closed_at"]
        assert [a["action"] for a in data["actions"] if a["actor"]=="facility-01"]==[
            "acknowledged","acted","closed"]
        page.get_by_role("button",name="규칙 · 운영 달력").click()
        fill(page)
        page.get_by_label("발생 기준").fill("1.5")
        with page.expect_response("**/api/v1/manage/rules/hvac") as result:
            page.get_by_role("button",name="규칙 저장").click()
        assert result.value.ok
        assert next(r["trip"] for r in get("rules") if r["code"]=="hvac")==1.5
        page.get_by_label("운영 날짜").fill("2030-01-02")
        page.get_by_label("일정 메모").fill("휴관일 시험")
        with page.expect_response("**/api/v1/manage/calendar/2030-01-02") as result:
            page.get_by_role("button",name="일정 저장").click()
        assert result.value.ok
        assert get("calendar?start=2030-01-02&end=2030-01-03")[0]["kind"]=="closed"
        assert page.evaluate("document.body.scrollWidth<=innerWidth")
        browser.close()


def test_reject_read_key():
    req=Request(BASE+"/api/v1/manage/alerts/1/actions",
                data=b'{"stage":"closed","note":"test"}',
                headers={"Content-Type":"application/json","X-API-Key":os.environ["READ_API_KEYS"],
                         "X-Actor":"test"})
    with pytest.raises(HTTPError) as failed:
        urlopen(req)
    assert failed.value.code==403

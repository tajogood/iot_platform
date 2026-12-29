"""Run only against a new, disposable demo stack."""
import os
from datetime import datetime, timezone, timedelta
import csv
import time

import pytest
from playwright.sync_api import sync_playwright, expect

from transport import CONTACT

pytestmark=pytest.mark.skipif(os.getenv("STAGE5_TEST")!="1",reason="disposable stage 5 stack only")
BASE="http://127.0.0.1:8000"
KEY=os.getenv("ADMIN_API_KEY")
HEAD={"X-Admin-Key":KEY,"X-Actor":"operator5"}


@pytest.fixture
def page():
    with sync_playwright() as p:
        browser=p.chromium.launch(executable_path=os.getenv("CHROMIUM") or None)
        tab=browser.new_page()
        tab.set_default_timeout(8000)
        tab.goto(BASE)
        yield tab
        browser.close()


def login(page,name):
    page.locator("nav").get_by_text(name,exact=True).click()
    panel=page.locator(".console.alerts")
    panel.get_by_label("작업자 ID").fill("operator5")
    panel.get_by_label("관리자 키").fill(KEY)
    panel.get_by_text("조회",exact=True).click()
    return panel


def test_reports(page):
    from openpyxl import load_workbook
    panel=login(page,"보고서")
    for kind,title in [("energy","날짜"),("alerts","발생 (KST)"),("reception","월")]:
        panel.get_by_label("보고서 종류").select_option(kind)
        panel.get_by_text("조회",exact=True).click()
        expect(panel.locator("th").first).to_have_text(title)
        for fmt in ["CSV","Excel"]:
            with page.expect_download() as event:
                panel.get_by_text(fmt+" 다운로드").click()
            path=event.value.path()
            if fmt=="Excel":
                assert event.value.suggested_filename.endswith(".xlsx")
                with open(path,"rb") as f:
                    book=load_workbook(f)
                assert book.active["A1"].value==title
            else:
                with open(path,encoding="utf-8-sig") as f:
                    assert next(csv.reader(f))[0]==title


def test_maintenance(page):
    panel=login(page,"센서 관리")
    panel.get_by_text("관리 · 누수 접점").click()
    panel.get_by_label("작업 선택").select_option("maintenance")
    panel.get_by_label("사유").fill("누수선 점검")
    page.once("dialog",lambda d:d.dismiss())
    panel.get_by_text("점검 시작 실행").click()
    expect(panel.get_by_text("점검 시작 실행")).to_be_visible()
    api=BASE+"/api/v1/manage/sensors"
    def current():
        return next(r for r in page.request.get(api,headers=HEAD).json()["points"] if r["point_id"]==CONTACT)
    row=current()
    assert row["state"]=="operating"
    change=dict(revision=row["revision"],reason="누수선 점검",state="maintenance",
                until=(datetime.now(timezone.utc)+timedelta(seconds=3)).isoformat())
    assert page.request.put(api+"/"+CONTACT,headers=HEAD,data=change).status==422
    change["confirm_safety"]=True
    assert page.request.put(api+"/"+CONTACT,headers=HEAD,data=change).ok
    assert current()["state"]=="maintenance"
    for _ in range(15):
        time.sleep(.4)
        if current()["state"]=="operating":
            break
    assert current()["state"]=="operating"


def test_register(page):
    panel=login(page,"센서 관리")
    panel.get_by_label("이름").fill("시험 온도")
    panel.get_by_text("시험 읽기 실행").click()
    expect(panel.get_by_text("시험값 23.5 degC")).to_be_visible()
    panel.get_by_label("작업 선택").select_option("register")
    panel.get_by_text("신규 등록 실행").click()
    panel.get_by_text("관리 · 시험 온도").click()
    panel.get_by_label("작업 선택").select_option("testing")
    panel.get_by_label("사유").fill("시험 시작")
    panel.get_by_text("시험 전환 실행").click()
    expect(panel.get_by_text("시험 중",exact=True)).to_be_visible()


def test_pages(page):
    for name in ("데이터 품질","관리"):
        panel=login(page,name)
        expect(panel.locator("table").first).to_be_visible()
    for width in (1280,390):
        page.set_viewport_size({"width":width,"height":850})
        for button in page.locator("nav button").all():
            button.click()
            assert page.evaluate("document.body.scrollWidth<=innerWidth"),button.inner_text()


def test_roles(page):
    api=BASE+"/api/v1/manage/"
    for role in ("viewer","operator","admin"):
        username="user-"+role
        issued=page.request.post(api+"accounts",headers=HEAD,data=dict(username=username,role=role))
        assert issued.ok
        headers={"X-Actor":username,"X-Admin-Key":issued.json()["key"]}
        assert page.request.get(api+"accounts",headers=headers).status==(200 if role=="admin" else 403)
        path=api+"reports/reception?start=2026-01-01&end=2026-01-31"
        assert page.request.get(path,headers=headers).ok
        assert page.request.post(api+"alerts/999999/actions",headers=headers,
            data=dict(stage="acknowledged",note="권한 시험")).status==(403 if role=="viewer" else 404)
        assert page.request.delete(api+"accounts/"+username,headers=HEAD).ok
        assert page.request.get(path,headers=headers).status==403


def test_door_and_comparison(page):
    api=BASE+"/api/v1/manage/"
    spec=dict(point_id="mediaart.hall.safety.door",name="출입문",source="contact",
              address=3,unit="bool",interval_s=1)
    result=page.request.post(api+"probe",headers=HEAD,data=spec).json()
    assert result["ok"] and result["reading"]["value"] in (0,1)
    month=datetime.now(timezone(timedelta(hours=9))).date().replace(day=1)
    data=page.request.get(BASE+"/local/comparison?month="+month.isoformat()).json()
    assert "power" in data and "usage" in data
    assert page.request.get(api+"reports/energy?start=2026-01-01&end=2026-02-01",headers=HEAD).status==422


def test_correction(page):
    panel=login(page,"데이터 품질")
    current=page.request.get(BASE+"/local/current").json()
    sample=current["readings"][-1]
    panel.get_by_label("센서 ID").fill(current["point_id"])
    panel.get_by_label("측정 시각 (ISO 8601)").fill(sample["ts"])
    panel.get_by_label("보정값").fill("4.1")
    panel.get_by_label("사유").fill("모의 검교정")
    panel.get_by_text("보정 저장",exact=True).click()
    expect(panel.get_by_text("보정 기록 저장 완료")).to_be_visible()
    rows=page.request.get(BASE+"/local/current").json()["readings"]
    assert any(r["ts"]==sample["ts"] and r["corrected"] and r["value"]==4.1 for r in rows)

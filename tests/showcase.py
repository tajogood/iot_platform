"""Run after npm run build and npm run preview:offline. Uses static fixtures only."""
from datetime import datetime, timezone
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright


def fixtures(route):
    now = datetime.now(timezone.utc).isoformat()
    sample = dict(ts=now, quality="good", state="operating", period=1, corrected=False)
    readings = [dict(sample, name=name, point_id="mediaart.exhibition1.env."+unit, unit=unit, value=value)
                for name, unit, value in [("전력","kW",4.52),("온도","degC",23.5),
                                         ("누수","bool",0),("누적","kWh",102)]]
    body = {"points":readings, "current":{"readings":readings[:1]},
            "overview":dict(minutes=120,kwh=9.5,alerts=0,visitors=[],now=now),
            "alerts":{"items":[],"collecting":[]}, "gw-01":{"offline":False,"apparent_lag_s":0},
            "meter-events":{"events":[]}, "aggregates":{"interval":"15m","readings":[]}}
    route.fulfill(json=body[urlsplit(route.request.url).path.split("/")[-1]])


def test_page(page,url,offline):
    errors=[]
    calls=[]
    page.on("pageerror",lambda e:errors.append(str(e)))
    page.on("request",lambda req:calls.append(req.url))
    page.goto(url)
    expect(page.locator(".room .top b")).to_have_text("제1전시실")
    for width in (1440,1024,390,320):
        page.set_viewport_size({"width":width,"height":950})
        assert page.evaluate("document.body.scrollWidth<=innerWidth")
    page.get_by_role("button",name="제2전시실 선택").click()
    expect(page.locator(".room .top b")).to_have_text("제2전시실")
    power=page.locator(".meters b").first
    summer=power.inner_text()
    page.get_by_text("봄",exact=True).click()
    assert power.inner_text()!=summer
    page.get_by_text("휴관일",exact=True).click()
    expect(page.locator(".meters b").nth(2)).to_have_text("0")
    page.get_by_label("시연 상황").select_option("2")
    expect(page.locator(".room strong")).to_have_text("운영 외 냉난방")
    page.locator(".bars button").nth(22).click()
    expect(page.locator(".room strong")).to_have_text("정상")
    page.get_by_label("시연 상황").select_option("1")
    expect(page.locator(".room strong")).to_have_text("누수 감지")
    page.get_by_text("평일",exact=True).click()
    page.get_by_label("시연 상황").select_option("3")
    expect(page.locator(".room strong")).to_have_text("환기 필요")
    page.locator(".bars button").first.click()
    expect(page.locator(".meters b").nth(1)).to_have_text("0.0")
    assert not any('/local/' in u or '/api/' in u for u in calls)
    if offline:
        assert all(u.startswith("file:") for u in calls)
    else:
        page.route("**/local/**",fixtures)
        page.get_by_text("현황으로 복귀").click()
        expect(page.locator("output")).to_have_text("4.52")
        expect(page.get_by_text("감지 없음",exact=True)).to_be_visible()
        for width in (390,1280):
            page.set_viewport_size({"width":width,"height":950})
            assert page.evaluate("document.body.scrollWidth<=innerWidth")
        page.get_by_text("시연 모드",exact=True).click()
        expect(page.locator(".floor")).to_be_visible()
    assert not errors, errors


if __name__=="__main__":
    dist=Path("web/dist").resolve()
    server=ThreadingHTTPServer(("127.0.0.1",0),partial(SimpleHTTPRequestHandler,directory=str(dist)))
    Thread(target=server.serve_forever,daemon=True).start()
    with sync_playwright() as p:
        browser=p.chromium.launch(executable_path=os.getenv("CHROMIUM") or None)
        for offline in (True,False):
            page=browser.new_page()
            page.set_default_timeout(6000)
            test_page(page,(dist/"LARIX-IoT.html").as_uri() if offline else
                      f"http://127.0.0.1:{server.server_port}/?demo=1",offline)
            page.close()
            print("Offline demo passed" if offline else "Console demo and return passed")
        browser.close()
    server.shutdown()

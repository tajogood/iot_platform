import os
import time
from datetime import datetime
from playwright.sync_api import sync_playwright

from simulator.meter import power


def test_power_on_screen():
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.getenv("CHROMIUM") or None)
        page = browser.new_page()
        page.goto(os.getenv("BASE_URL", "http://127.0.0.1:8000"))
        page.get_by_text("모의 자료").wait_for()
        page.get_by_text("정상 수신").wait_for(timeout=20000)
        page.locator("canvas").first.wait_for()
        page.get_by_text("23.5 °C", exact=True).wait_for(timeout=10000)
        page.get_by_text("감지 없음", exact=True).wait_for(timeout=13000)
        page.get_by_text("누수 감지", exact=True).wait_for(timeout=10000)
        for width in [1280, 390, 1280]:
            page.set_viewport_size({"width": width, "height": 900})
            assert page.evaluate("document.body.scrollWidth <= innerWidth")
            slot = int(time.time() // 3) + 1
            change = slot * 3
            expected = f"{power(slot)/100:.2f}"
            page.wait_for_function("""([value, since]) => {
                const node = document.querySelector('output')
                return node.innerText === value && Date.parse(node.dataset.ts) >= since
            }""", arg=[expected, change * 1000], timeout=13000)
            page.evaluate("() => new Promise(resolve => requestAnimationFrame(()=>requestAnimationFrame(()=>resolve(true))))")
            shown = time.time()
            measured = datetime.fromisoformat(page.locator("output").get_attribute("data-ts")).timestamp()
            print(f"{width}px {expected}kW change={shown-change:.3f}s sample={shown-measured:.3f}s")
            assert 0 <= shown - measured <= shown - change <= 10
        browser.close()

"""Use only with the isolated CI simulator. Registers one test sensor."""
import os
from pathlib import Path
from playwright.sync_api import expect, sync_playwright


def check():
    key = os.environ['ADMIN_API_KEY']
    Path('screens').mkdir(exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(
            http_credentials={'username': 'bootstrap', 'password': key},
            viewport={'width': 1480, 'height': 1000},
            locale='ko-KR', timezone_id='Asia/Seoul')
        page.set_default_timeout(25000)

        def shot(name):
            page.screenshot(path=f'screens/{name}.png', full_page=True,
                            mask=[page.locator('input[type=password]')], mask_color='#e0ebe8')

        def click(name):
            page.get_by_role('button', name=name, exact=True).click()

        page.goto('http://127.0.0.1:8000/')
        expect(page.get_by_text('감지 없음', exact=True).first).to_be_visible(timeout=60000)
        page.wait_for_timeout(4500)
        shot('01-overview')
        click('센서 관리')
        expect(page.get_by_role('button', name='+ 센서 등록')).to_be_enabled()
        expect(page.get_by_label('관리자 키')).to_have_count(0)
        click('+ 센서 등록')
        name = '창고 습도'
        for field, value in dict(point='mediaart.storage.env.humidity', name=name,
                                 address='11', unit='%', scale='1').items():
            page.locator(f'input[name="{field}"]').fill(value)
        click('시험 읽기 실행')
        expect(page.locator('.console [role=status]')).to_contain_text('시험값')
        page.get_by_label('작업 선택').select_option('register')
        shot('02-register')
        click('신규 등록 실행')
        expect(page.get_by_text('설정 저장 완료')).to_be_visible()
        click('새로고침')
        click('관리 · ' + name)
        expect(page.get_by_text(name + ' · mediaart.storage.env.humidity', exact=True)).to_be_visible()
        shot('03-saved')
        page.get_by_label('작업 선택').select_option('testing')
        page.get_by_label('사유').fill('모의 장비 수신 확인')
        click('시험 전환 실행')
        expect(page.get_by_text('설정 저장 완료')).to_be_visible()
        page.reload()
        click('센서 관리')
        expect(page.get_by_role('button', name='+ 센서 등록')).to_be_enabled()
        expect(page.get_by_label('관리자 키')).to_have_count(0)
        expect(page.locator('tr').filter(has_text=name)).to_contain_text('시험 중')
        click('관리 · ' + name)
        page.get_by_label('작업 선택').select_option('operating')
        expect(page.get_by_label('현장값')).to_be_visible()
        shot('04-verify')
        page.wait_for_function('''async () => {
            const rows = await (await fetch('/local/points')).json()
            return rows.some(r => r?.point_id === 'mediaart.storage.env.humidity'
                                  && r.quality === 'good' && r.value != null)
        }''', timeout=90000, polling=1500)
        assert page.evaluate("async () => (await fetch('/api/v1/manage/sensors')).status") == 403
        browser.close()


if __name__ == '__main__':
    if os.environ.get('GITHUB_ACTIONS') != 'true':
        raise SystemExit('Run in isolated GitHub Actions only')
    check()

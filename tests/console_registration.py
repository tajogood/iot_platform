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
        page.on('pageerror', lambda error: print('Console error',error.name,str(error)[:150]))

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
        from datetime import datetime, timezone
        from uuid import uuid4
        click('게이트웨이 관리')
        click('+ 게이트웨이 등록')
        page.get_by_label('게이트웨이 ID').fill('gw-02')
        page.get_by_label('장비명').fill('농장 수집기')
        page.get_by_label('설치 위치').fill('1동')
        click('등록 및 키 발급')
        token = page.locator('.issued code').inner_text()
        click('키 확인 완료')
        url = 'http://127.0.0.1:8000/api/v1/gateways/gw-02/'
        def send(key, data=None):
            response = page.request.post(url + ('heartbeat' if data is None else 'readings'),
                                         headers={'X-Gateway-Key':key},data=data)
            return response.status
        assert send(token)==200
        click('센서 관리')
        click('+ 센서 등록')
        page.get_by_label('통신 방식').select_option('push')
        page.locator('select[name=gateway]').select_option('gw-02')
        pid='farm.house1.env.temp'
        page.locator('input[name=point]').fill(pid)
        page.locator('input[name=name]').fill('1동 온도')
        click('신규 등록 실행')
        expect(page.get_by_text('설정 저장 완료')).to_be_visible()
        packet=dict(message_id=str(uuid4()),readings=[dict(point_id=pid,
                    ts=datetime.now(timezone.utc).isoformat(),value=22.7,quality='good')])
        assert send(token,packet)==403
        click('관리 · 1동 온도')
        page.get_by_label('사유').fill('수신 검사')
        click('시험 전환 실행')
        expect(page.get_by_text('설정 저장 완료')).to_be_visible()
        assert send(token,packet)==200
        assert send(token,packet)==200
        packet['readings'][0]['value']=99
        assert send(token,packet)==409
        packet['readings'][0]['point_id']='mediaart.storage.env.humidity'
        assert send(token,packet)==403
        click('게이트웨이 관리')
        click('연결 센서 1개 보기')
        expect(page.get_by_text('22.7 degC')).to_be_visible()
        shot('05-gateways')
        page.on('dialog',lambda d:d.accept())
        click('수신 중지')
        expect(page.get_by_text('수신 재개',exact=True)).to_be_enabled()
        assert send(token)==403
        click('수신 재개')
        expect(page.get_by_text('수신 중지',exact=True)).to_be_enabled()
        assert send(token)==200
        click('키 재발급')
        new_token=page.locator('.issued code').inner_text()
        assert send(token)==401 and send(new_token)==200
        click('키 확인 완료')
        click('수정')
        page.get_by_label('설치 위치').fill('2동')
        click('수정 저장')
        expect(page.locator('.meta').filter(has_text='2동')).to_be_visible()
        click('+ 게이트웨이 등록')
        page.get_by_label('게이트웨이 ID').fill('gw-03')
        page.get_by_label('장비명').fill('창고 수집기')
        click('등록 및 키 발급')
        other=page.locator('.issued code').inner_text()
        click('키 확인 완료')
        assert send(other)==401
        url=url.replace('gw-02','gw-03')
        packet['message_id']=str(uuid4())
        packet['readings'][0]['point_id']=pid
        assert send(other)==200 and send(other,packet)==403
        click('센서 관리')
        click('+ 센서 등록')
        page.get_by_label('통신 방식').select_option('direct')
        direct_id='farm.house2.env.temp'
        page.locator('input[name=point]').fill(direct_id)
        page.locator('input[name=name]').fill('직접 온도')
        page.get_by_label('JSON 측정값 경로').fill('data.temp')
        click('신규 등록 실행')
        sensor_key=page.locator('.sensorGuide code').inner_text()
        click('센서 키 확인 완료')
        endpoint='http://127.0.0.1:8000/api/v1/sensors/'+direct_id+'/push'
        def post(sensor_key,payload,mid=None):
            headers={'X-Sensor-Key':sensor_key}
            if mid:
                headers['X-Message-ID']=mid
            result=page.request.post(endpoint,headers=headers,data=payload)
            print('Direct sensor HTTP status',result.status)
            return result.status
        body={'data':{'temp':23.5}}
        assert post(sensor_key,body)==403
        click('관리 · 직접 온도')
        page.get_by_label('사유').fill('직접 수신 시험')
        click('시험 전환 실행')
        expect(page.get_by_text('설정 저장 완료')).to_be_visible()
        assert post(other,body)==401
        assert post(sensor_key,{'value':1})==422
        mid=str(uuid4())
        assert post(sensor_key,body,mid)==200
        assert post(sensor_key,body,mid)==200
        assert post(sensor_key,{'data':{'temp':33}},mid)==409
        click('새로고침')
        expect(page.locator('tr').filter(has_text='직접 온도')).to_contain_text('23.5 degC')
        click('관리 · 직접 온도')
        click('센서 키 재발급')
        fresh=page.locator('.sensorGuide code').inner_text()
        click('센서 키 확인 완료')
        assert post(sensor_key,body)==401
        assert post(fresh,body)==200
        page.get_by_label('작업 선택').select_option('disabled')
        page.get_by_label('사유').fill('시험 종료')
        click('사용 중지 실행')
        expect(page.get_by_text('설정 저장 완료')).to_be_visible()
        assert post(fresh,body)==403
        click('수신 모니터')
        expect(page.get_by_role('button',name='직접 온도',exact=True)).to_be_visible()
        expect(page.locator('tr').filter(has_text='직접 온도')).to_contain_text('사용 중지')
        click('직접 온도')
        expect(page.get_by_label('최근 측정 추이')).to_be_visible()
        click('선택한 송신처만 보기')
        for code, count in [(401,2),(403,2),(409,1),(422,1)]:
            record=page.locator('.monitor tr').filter(has_text='HTTP '+str(code))
            expect(record).to_contain_text('farm.house2.env.temp')
            expect(record).to_contain_text(str(count)+'건')
        click('자동 갱신 정지')
        page.get_by_label('센서 검색').fill('house2')
        expect(page.get_by_role('button',name='1동 온도',exact=True)).to_have_count(0)
        expect(page.get_by_role('button',name='직접 온도',exact=True)).to_be_visible()
        click('자동 갱신 시작')
        page.get_by_label('센서 검색').fill('')
        click('전체 보기')
        click('1동 온도')
        expect(page.get_by_label('최근 측정 추이')).to_be_visible()
        snapshot=page.evaluate("""async () => (await fetch('/api/v1/manage/sensors/monitor?point_id=farm.house2.env.temp',
          {headers:{'X-Sensor-Console':'1'}})).json()""")
        assert len(snapshot['history'])==2
        assert all(s not in str(snapshot) for s in (key,token,fresh,sensor_key))
        assert any(r['sender']=='gw-03' and r['code']==403 for r in snapshot['errors'])
        assert page.evaluate("async () => (await fetch('/api/v1/manage/sensors/monitor')).status")==403
        shot('06-monitor')
        for width in (390,320,1024,1440):
            page.set_viewport_size({'width':width,'height':850})
            chart=page.get_by_label('최근 측정 추이')
            expect(chart).to_be_visible()
            page.wait_for_function('''() => {
                const canvas=document.querySelector('.monitor canvas')
                return canvas && Math.abs(canvas.clientWidth-canvas.closest('[aria-label]').clientWidth)<2
            }''')
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), width
        import subprocess
        page.set_viewport_size({'width':1440,'height':960})
        click('센서 관리')
        topic='farm/house4/env'
        def publish(payload,retain=False):
            subprocess.run(['docker','compose','exec','-T','field-broker','mosquitto_pub',
                            '-h','localhost','-p','8883','--cafile','/field/server.crt',
                            '-u','check','-P','ci-only','-q','1','-t',topic,'-m',payload]
                           +(['-r'] if retain else []),check=True,timeout=12)
        publish('{"env":{"temp":88,"rh":99}}',True)
        for suffix,unit in [('temp','degC'),('rh','%')]:
            click('+ 센서 등록')
            page.get_by_label('통신 방식').select_option('mqtt')
            page.locator('input[name=point]').fill('farm.house4.env.'+suffix)
            page.locator('input[name=name]').fill('MQTT '+suffix)
            page.get_by_label('JSON 측정값 경로').fill('env.'+suffix)
            page.locator('input[name=unit]').fill(unit)
            if suffix=='temp':
                page.get_by_label('MQTT 토픽').fill('other/house4')
                click('신규 등록 실행')
                expect(page.get_by_text('외부 MQTT 설정과 허용 토픽 접두어를 확인하세요')).to_be_visible()
            page.get_by_label('MQTT 토픽').fill(topic)
            click('신규 등록 실행')
            expect(page.get_by_text('설정 저장 완료')).to_be_visible()
            click('관리 · MQTT '+suffix)
            page.get_by_label('사유').fill('구독 시험')
            click('시험 전환 실행')
            expect(page.get_by_text('설정 저장 완료')).to_be_visible()
        click('수신 모니터')
        def wait_subscription(expected):
            for _ in range(30):
                status=page.evaluate('''async () => (await (await fetch('/api/v1/manage/sensors/monitor',
                  {headers:{'X-Sensor-Console':'1'}})).json()).mqtt''')
                if (topic in status['subscribed'])==expected:
                    return
                page.wait_for_timeout(500)
            raise AssertionError(status['status']+' rejected='+str(topic in status['rejected']))
        wait_subscription(True)
        expect(page.get_by_text('구독 중',exact=True)).to_be_visible(timeout=15000)
        def samples():
            return page.evaluate("""async () => (await (await fetch('/api/v1/manage/sensors/monitor?point_id=farm.house4.env.temp',
                {headers:{'X-Sensor-Console':'1'}})).json()).history""")
        assert samples()==[]
        publish('{"bad":1}')
        expect(page.get_by_text('JSON 경로·값 확인',exact=False)).to_be_visible(timeout=15000)
        publish('{"env":{"temp":21.8,"rh":63}}')
        expect(page.locator('tr').filter(has_text='MQTT temp')).to_contain_text('21.8 degC',timeout=15000)
        expect(page.locator('tr').filter(has_text='MQTT rh')).to_contain_text('63 %',timeout=15000)
        assert len(samples())==1
        page.get_by_label('표시 범위').select_option('mqtt')
        shot('07-mqtt')
        click('센서 관리')
        click('센서별 알림 기준')
        sensor_id='farm.house4.env.temp'
        page.get_by_label('알림 대상 센서').select_option(sensor_id)
        page.get_by_label('상한 사용').check()
        page.get_by_label('하한 사용').check()
        def fill_rule(side,trip,release,hold):
            for field,n in [('Trip',trip),('Release',release),('Hold',hold)]:
                page.locator(f'input[name="{side+field}"]').fill(str(n))
        fill_rule('upper',30,31,0)
        fill_rule('lower',10,12,1)
        click('알림 기준 저장')
        expect(page.get_by_text('상한 복귀값은 상한 발생값보다 작아야 합니다')).to_be_visible()
        fill_rule('upper',30,28,0)
        shot('08-thresholds')
        click('알림 기준 저장')
        expect(page.get_by_text('알림 기준 저장 완료')).to_be_visible()
        expect(page.get_by_text('하한 10 · 상한 30')).to_be_visible()
        click('관리 · MQTT temp')
        page.get_by_label('작업 선택').select_option('operating')
        page.get_by_label('현장값').fill('21.8')
        page.get_by_label('화면값').fill('21.8')
        page.get_by_label('대조 확인').check()
        page.get_by_label('사유').fill('시뮬레이터 대조')
        click('운영 전환 실행')
        expect(page.get_by_text('설정 저장 완료')).to_be_visible()

        def alarm(code,active):
            page.wait_for_function("""async ([pid,code,active]) => {
                const feed=await (await fetch('/local/alerts?limit=500')).json()
                const found=feed.items.filter(a=>a.target===pid && a.code===code)
                return found.length===1 && (!found[0].recovered_at)===active
            }""",arg=[sensor_id,code,active],polling=300,timeout=12000)

        def temperature(value):
            import json
            publish(json.dumps({'env':{'temp':value,'rh':62}}))
            page.wait_for_function("""async value=>{
                const data=await (await fetch('/api/v1/manage/sensors/monitor?point_id=farm.house4.env.temp',
                  {headers:{'X-Sensor-Console':'1'}})).json()
                return data.history[0]?.value===value
            }""",arg=value,polling=200)
        temperature(32)
        alarm('upper',True)
        temperature(29)
        page.wait_for_timeout(1200)
        alarm('upper',True)
        click('알림')
        expect(page.get_by_text('센서 상한 초과',exact=True)).to_be_visible()
        temperature(28)
        alarm('upper',False)
        temperature(9)
        page.wait_for_timeout(1200)
        assert not page.evaluate("""async()=> (await (await fetch('/local/alerts?limit=500')).json()).items.some(
            a=>a.target==='farm.house4.env.temp' && a.code==='lower')""")
        temperature(8)
        alarm('lower',True)
        temperature(12)
        alarm('lower',False)
        assert samples()[0]["value"]==12
        click('센서 관리')
        for suffix in ('temp','rh'):
            click('관리 · MQTT '+suffix)
            page.get_by_label('작업 선택').select_option('disabled')
            page.get_by_label('사유').fill('구독 종료')
            click('사용 중지 실행')
            expect(page.get_by_text('설정 저장 완료')).to_be_visible()
        click('수신 모니터')
        wait_subscription(False)
        expect(page.get_by_text('미구독',exact=True)).to_be_visible(timeout=15000)
        stopped=samples()
        assert stopped[0]["value"]==12
        publish('{"env":{"temp":77,"rh":84}}')
        page.wait_for_timeout(750)
        assert samples()==stopped
        click('사업장 관리')
        def create_branch(company):
            for label,name in [('고객사',company),('사업장','시험 농장'),('구역','1동')]:
                page.get_by_label(label+'명',exact=True).fill(name)
                click(label+' 등록')
            expect(page.locator('.placement .top b')).to_have_text(company+' / 시험 농장 / 1동')
        create_branch('고객 A')
        click('이름 변경')
        page.get_by_label('구역명',exact=True).fill('2동')
        click('변경 저장')
        first='고객 A / 시험 농장 / 2동'
        expect(page.locator('.placement .top b')).to_have_text(first)
        click('+ 고객사 추가')
        page.get_by_label('고객사명',exact=True).fill('고객 A')
        click('고객사 등록')
        expect(page.get_by_role('alert')).to_contain_text('같은 위치에 이미 등록된 이름')
        create_branch('고객 B')
        second='고객 B / 시험 농장 / 1동'
        click('+ 고객사 추가')
        page.get_by_label('gateway:gw-02',exact=True).check()
        page.get_by_label('sensor:'+direct_id,exact=True).check()
        page.get_by_label('배치할 구역').select_option(label=first)
        click('선택 장비 배치')
        expect(page.get_by_text('2대 배치 변경 완료')).to_be_visible()
        page.get_by_label('gateway:gw-02',exact=True).check()
        page.get_by_label('배치할 구역').select_option(label=second)
        click('선택 장비 배치')
        expect(page.get_by_text('1대 배치 변경 완료')).to_be_visible()
        shot('09-inventory')
        page.set_viewport_size({'width':390,'height':850})
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
        page.set_viewport_size({'width':1440,'height':960})
        # Reject a stale batch without applying the valid first row.
        status=page.evaluate("""async pid=>(await fetch('/api/v1/manage/inventory/placements',{
          method:'PUT',headers:{'X-Sensor-Console':'1','Content-Type':'application/json'},
          body:JSON.stringify({zone_id:null,assets:[{key:'sensor:'+pid,revision:1},{key:'gateway:gw-02',revision:1}]})
        })).status""",direct_id)
        assert status==409
        assert page.evaluate("async ()=>(await fetch('/api/v1/manage/inventory')).status")==403
        page.reload()
        click('수신 모니터')
        page.get_by_label('사업장 범위').select_option(label='고객 A')
        expect(page.get_by_role('button',name='직접 온도',exact=True)).to_be_visible()
        expect(page.get_by_role('button',name='1동 온도',exact=True)).to_have_count(0)
        page.get_by_label('사업장 범위').select_option(label=second)
        expect(page.get_by_role('button',name='직접 온도',exact=True)).to_have_count(0)
        click('1동 온도')
        expect(page.get_by_label('최근 측정 추이')).to_be_visible()
        expect(page.locator('.monitor table').filter(has_text='원본값').last).to_contain_text('22.7 degC')
        click('사업장 관리')
        def issue(company,username):
            page.locator('.tree button').filter(has_text=company).click()
            page.locator('.readerBox summary').click()
            page.get_by_label('고객 계정 ID',exact=True).fill(username)
            click('고객 계정 발급')
            result=page.locator('.customerKey code').inner_text()
            click('접속 키 확인 완료')
            return result
        key_a=issue('고객 A','reader-a')
        key_b=issue('고객 B','reader-b')
        portal=browser.new_page(viewport={'width':390,'height':850})
        origin='http://127.0.0.1:8000'
        portal.goto(origin+'/customer')
        def read(username,secret,point=None):
            endpoint=origin+'/api/v1/customer/overview'
            if point:
                endpoint+='?point_id='+point
            return portal.request.get(endpoint,headers={'X-Customer-ID':username,'X-Customer-Key':secret})
        assert read('reader-a',key_a,pid).status==404
        assert read('reader-b',key_b,direct_id).status==404
        def save_cards(username,secret,order):
            return portal.request.put(origin+'/api/v1/customer/dashboard',
                headers={'X-Customer-ID':username,'X-Customer-Key':secret},
                data=dict(order=order,hidden=[],compact=False,revision=0))
        assert save_cards('reader-b',key_b,[direct_id]).status==422
        assert read('reader-b',key_a).status==401
        assert read('reader-b',key_b,pid).json()['history']==[]
        assert read('reader-a',key_a,direct_id).json()['points'][0]['value'] is None
        assert portal.request.get(origin+'/local/points').status==401
        assert portal.request.get(origin+'/api/v1/manage/sensors',headers={
            'X-Actor':'reader-b','X-Admin-Key':key_b}).status==403
        url=url.replace('gw-03','gw-02')
        def update_sensor(value):
            return send(new_token,dict(message_id=str(uuid4()),readings=[dict(
                point_id=pid,ts=datetime.now(timezone.utc).isoformat(),value=value,quality='good')]))
        assert update_sensor(24.1)==200
        portal.get_by_label('고객 계정 ID').fill('reader-b')
        portal.get_by_label('접속 키').fill(key_b)
        portal.get_by_role('button',name='로그인').click()
        expect(portal.locator('#customer')).to_have_text('고객 B')
        expect(portal.locator('#cards button')).to_have_count(1)
        portal.locator('#cards button').click()
        expect(portal.locator('#history tr')).to_have_count(1)
        expect(portal.locator('#history')).to_contain_text('24.1')
        assert portal.evaluate('document.documentElement.scrollWidth<=innerWidth')
        portal.screenshot(path='screens/10-customer.png',full_page=True)
        click('접속 키 재발급')
        rotated=page.locator('.customerKey code').inner_text()
        click('접속 키 확인 완료')
        assert read('reader-b',key_b).status==401
        assert read('reader-b',rotated,pid).status==200
        portal.get_by_role('button',name='새로고침').click()
        expect(portal.locator('#login')).to_be_visible()
        expect(portal.locator('#cards button')).to_have_count(0)
        page.get_by_label('gateway:gw-02',exact=True).check()
        page.get_by_label('배치할 구역').select_option(label=first)
        click('선택 장비 배치')
        expect(page.get_by_text('1대 배치 변경 완료')).to_be_visible()
        assert read('reader-b',rotated,pid).status==404
        assert read('reader-a',key_a,pid).json()['history']==[]
        assert update_sensor(26.5)==200
        assert [r['value'] for r in read('reader-a',key_a,pid).json()['history']]==[26.5]
        click('계정 폐기')
        expect(page.get_by_text('폐기됨',exact=True)).to_be_visible()
        assert read('reader-b',rotated).status==401
        def login_a():
            portal.get_by_label('고객 계정 ID').fill('reader-a')
            portal.get_by_label('접속 키').fill(key_a)
            portal.get_by_role('button',name='로그인').click()
        login_a()
        expect(portal.locator('#cards button')).to_have_count(2)
        portal.locator('#edit').click()
        portal.locator('#ordering button').nth(1).click()
        portal.locator('#ordering input').last.uncheck()
        portal.locator('#compact').check()
        portal.locator('#save').click()
        expect(portal.locator('#cards.compact button')).to_have_count(1)
        assert save_cards('reader-a',key_a,[]).status==409
        portal.reload()
        login_a()
        expect(portal.locator('#cards.compact button')).to_have_count(1)
        portal.locator('#edit').click()
        portal.locator('#reset').click()
        portal.locator('#save').click()
        expect(portal.locator('#cards button')).to_have_count(2)
        portal.close()

        from openpyxl import load_workbook
        from tempfile import TemporaryDirectory
        click('센서 관리')
        page.get_by_text('엑셀 일괄 등록',exact=True).click()
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'batch.xlsx'
            with page.expect_download() as download:
                click('양식 다운로드')
            download.value.save_as(path)
            book=load_workbook(path)
            sheet=book['센서 등록']
            sheet.append(['farm.bulk.env.temp','일괄 온도','direct','degC',60])
            sheet.append(['farm.bulk.env.temp','일괄 습도','direct','%',60])
            book.save(path)
            field=page.get_by_label('센서 엑셀 파일')
            field.set_input_files(path)
            click('파일 검증')
            expect(page.get_by_text('등록 보류 · 오류 1건')).to_be_visible()
            sheet['A3']='farm.bulk.env.humidity'
            book.save(path)
            field.set_input_files(path)
            click('파일 검증')
            expect(page.get_by_text('2개 검증 완료',exact=True)).to_be_visible()
            click('2개 등록 확정')
            expect(page.get_by_text('2개 등록 완료',exact=True)).to_be_visible()
            with page.expect_download() as keys:
                click('수신 키 저장')
            import json
            assert set(json.loads(keys.value.path().read_text()))=={'farm.bulk.env.temp','farm.bulk.env.humidity'}
            click('키 확인 완료')
            expect(page.get_by_text('일괄 온도',exact=True).first).to_be_visible()
            expect(page.get_by_text('일괄 습도',exact=True).first).to_be_visible()
        # Authenticated, otherwise rejected gateway packets only supply candidate IDs.
        def unknown_packet(point):
            return dict(message_id=str(uuid4()),readings=[dict(point_id=point,
                ts=datetime.now(timezone.utc).isoformat(),value=23.2,quality='good')])
        unknown='farm.discover.env.temp'
        assert send(token,unknown_packet('farm.denied.env.temp'))==401
        assert send(new_token,unknown_packet(unknown))==403
        assert page.request.get(origin+'/api/v1/manage/sensors/discovery',
            headers={'X-Admin-Key':key_a,'X-Actor':'reader-a'}).status==403
        toggle=page.get_by_text('미등록 센서 찾기',exact=True)
        toggle.click()
        expect(page.get_by_text('gw-02 · '+unknown,exact=True)).to_be_visible()
        expect(page.get_by_text('gw-02 · farm.denied.env.temp',exact=True)).to_have_count(0)
        page.get_by_text('gw-02 · '+unknown,exact=True).locator('../..').get_by_role('button').click()
        expect(page.locator('input[name=point]')).to_have_value(unknown)
        expect(page.locator('select[name=gateway]')).to_have_value('gw-02')
        page.locator('input[name=name]').fill('탐색 온도')
        page.locator('input[name=unit]').fill('degC')
        click('신규 등록 실행')
        expect(page.get_by_role('button',name='관리 · 탐색 온도',exact=True)).to_be_visible()
        assert send(new_token,unknown_packet(unknown))==403

        # Separate TLS discovery client must not replay retained data or store messages.
        toggle.click()
        click('MQTT 60초 탐색')
        expect(page.get_by_text('MQTT · farm/# · 탐색 중',exact=False)).to_be_visible(timeout=15000)
        topic='other/discover'
        publish('{"outside":17}')
        topic='farm/discover'
        publish('{"env":{"rh":66},"token":789,"note":"hello"}')
        target=page.get_by_text('farm/discover → env.rh',exact=True)
        expect(target).to_be_visible(timeout=15000)
        expect(page.get_by_text('other/discover → outside')).to_have_count(0)
        expect(page.get_by_text('farm/discover → token')).to_have_count(0)
        expect(page.get_by_text('gw-02 · '+unknown,exact=True)).to_have_count(0)
        click('탐색 중지')
        expect(page.get_by_role('button',name='MQTT 60초 탐색')).to_be_visible(timeout=12000)
        target.locator('../..').get_by_role('button').click()
        expect(page.get_by_label('MQTT 토픽')).to_have_value(topic)
        expect(page.get_by_label('JSON 측정값 경로')).to_have_value('env.rh')
        page.locator('input[name=point]').fill('farm.discover.env.rh')
        page.locator('input[name=name]').fill('탐색 습도')
        page.locator('input[name=unit]').fill('%')
        click('신규 등록 실행')
        expect(page.get_by_role('button',name='관리 · 탐색 습도',exact=True)).to_be_visible()
        toggle.click()
        expect(page.get_by_text('미등록 후보 0개',exact=False)).to_be_visible(timeout=10000)
        # Binary controls use an explicitly advertised, simulated output only.
        output=dict(channel='relay1',name='모의 환기팬',kind='fan')
        control=origin+'/api/v1/manage/gateways/gw-02/commands'
        admin_headers={'X-Actor':'operator-test','X-Admin-Key':key}
        def order():
            return dict(**output,desired=True,command_id=str(uuid4()),reason='모의 시험')
        def device(path='poll',data=None,secret=new_token,base=url):
            return page.request.post(base+'commands/'+path,headers={'X-Gateway-Key':secret},
                                     data=data if data is not None else dict(outputs=[output]))
        assert device(secret=token).status==401
        assert page.request.post(control,headers=admin_headers,data=order()).status==409
        assert device().json()=={'commands':[]}
        assert page.request.post(control,headers={'X-Actor':'reader-a','X-Admin-Key':key_a},data=order()).status==403
        assert page.request.post(control,headers=admin_headers,data={**order(),'channel':'unknown'}).status==409
        click('게이트웨이 관리')
        box=page.locator('.gateway').filter(has_text='gw-02').first
        box.get_by_role('button',name='장비 제어').click()
        box.get_by_role('button',name='켜기',exact=True).click()
        box.get_by_label('제어 사유').fill('환기 시험')
        box.get_by_role('button',name='명령 전송 확정').click()
        expect(box.locator('.outputs tbody')).to_contain_text('전달 대기')
        assert page.request.post(control,headers=admin_headers,data=order()).status==409
        cmd,=device().json()['commands']
        assert cmd['channel']=='relay1' and cmd['desired'] is True
        assert device().json()['commands']==[]
        ack=cmd['command_id']+'/result'
        assert device(ack,dict(actual=True),other,url.replace('gw-02','gw-03')).status==404
        assert device(ack,dict(actual=True)).json()['status']=='success'
        assert device(ack,dict(actual=True)).status==200
        assert device(ack,dict(actual=False)).status==409
        expect(box.locator('.outputs tbody')).to_contain_text('성공',timeout=10000)
        failed=order()
        assert page.request.post(control,headers=admin_headers,data=failed).status==200
        assert device().json()['commands'][0]['command_id']==failed['command_id']
        assert device(failed['command_id']+'/result',dict(actual=False,note='불일치')).json()['status']=='failed'
        assert page.request.post(control,headers=admin_headers,data=failed).status==409
        queued=order()
        assert page.request.post(control,headers=admin_headers,data=queued).status==200
        assert page.request.post(control+'/'+queued['command_id']+'/cancel',headers=admin_headers).status==200
        assert device().json()['commands']==[]
        assert page.request.post(control,headers=admin_headers,data=order()).status==200
        assert device(data=dict(outputs=[])).json()['commands']==[]
        assert page.request.get(control,headers=admin_headers).json()['history'][0]['status']=='cancelled'
        # The device polls only when the test explicitly requests a decision.
        sensors_url=origin+'/api/v1/manage/sensors'
        current=next(r for r in page.request.get(sensors_url,headers=admin_headers).json()['points']
                     if r['point_id']==pid)
        assert page.request.put(sensors_url+'/'+pid,headers=admin_headers,data=dict(
            revision=current['revision'],state='operating',verified=True,field_value=26.5,
            screen_value=26.5,reason='자동제어 모의 검증')).status==200
        def rules():
            return page.request.get(control,headers=admin_headers).json()['rules']
        def change_rule(action,version):
            return page.request.post(control+'/rules/change',headers=admin_headers,
                                     data=dict(action=action,version=version))
        assert device().json()['commands']==[]
        rule_url=control+'/rules'
        assert page.request.post(rule_url,headers=admin_headers,data=dict(output=output,interval=5,
            condition=dict(mode='sensor',point_id=direct_id,low=27,high=30,on_high=True))).status==409
        box.get_by_text('자동제어 규칙 추가',exact=True).click()
        box.get_by_label('제어 출력').select_option('relay1')
        box.get_by_label('기준 센서').select_option(pid)
        box.get_by_label('하한',exact=True).fill('27')
        box.get_by_label('상한',exact=True).fill('30')
        box.get_by_label('제어 방향').select_option('high')
        box.get_by_label('최소 전환 간격 (초)').fill('5')
        box.get_by_role('button',name='규칙 저장').click()
        expect(box.locator('.autoRule')).to_contain_text('활성화 대기')
        prior=rules()[0]['version']
        assert update_sensor(32)==200
        assert device().json()['commands']==[]
        box.get_by_role('button',name='규칙 활성화').click()
        expect(box.get_by_role('button',name='규칙 중지')).to_be_visible()
        assert change_rule('enable',prior).status==409
        assert device().json()['commands']==[]
        assert send(new_token,dict(message_id=str(uuid4()),readings=[dict(
            point_id=pid,ts=datetime.now(timezone.utc).isoformat(),value=32,quality='out_of_range')]))==200
        assert device().json()['commands']==[]
        assert '품질 이상' in rules()[0]['message']
        assert update_sensor(30)==200
        auto,=device().json()['commands']
        assert auto['desired'] is True
        assert device(auto['command_id']+'/result',dict(actual=True)).status==200
        assert device().json()['commands']==[]
        assert update_sensor(28)==200
        assert device().json()['commands']==[]
        assert update_sensor(27)==200
        assert device().json()['commands']==[]
        page.wait_for_timeout(5200)
        off,=device().json()['commands']
        assert off['desired'] is False
        assert device(off['command_id']+'/result',dict(actual=None)).json()['status']=='failed'
        assert device().json()['commands']==[]
        assert not rules()[0]['enabled']
        assert change_rule('delete',rules()[0]['version']).status==200
        schedule=dict(output=output,interval=60,condition=dict(mode='schedule',start='22:00',end='06:00'))
        saved=page.request.post(rule_url,headers=admin_headers,data=schedule)
        assert change_rule('enable',saved.json()['version']).status==200
        scheduled,=device().json()['commands']
        from datetime import timedelta
        hour=(datetime.fromisoformat(scheduled['expires_at'].replace('Z','+00:00'))-
              timedelta(seconds=30)).astimezone(timezone(timedelta(hours=9))).hour
        assert scheduled['desired']==(hour>=22 or hour<6)
        assert device(scheduled['command_id']+'/result',dict(actual=scheduled['desired'])).status==200
        assert page.request.post(control,headers=admin_headers,data=order()).status==200
        assert not rules()[0]['enabled']
        assert change_rule('delete',rules()[0]['version']).status==200
        manual,=device().json()['commands']
        assert device(manual['command_id']+'/result',dict(actual=True)).status==200
        extra=dict(channel='relay2',name='보조 팬',kind='fan')
        def group_poll():
            return device(data=dict(outputs=[output,extra])).json()['commands']
        for stage in ('testing','operating'):
            sensor=next(r for r in page.request.get(sensors_url,headers=admin_headers).json()['points']
                        if r['point_id']==unknown)
            assert page.request.put(sensors_url+'/'+unknown,headers=admin_headers,data=dict(
                revision=sensor['revision'],state=stage,verified=True,field_value=28,screen_value=28,
                reason='복합 조건 모의 시험')).status==200
        assert group_poll()==[]
        def command_history():
            return page.request.get(control,headers=admin_headers).json()['history']
        before=command_history()
        def simulate(rule,**inputs):
            res=page.request.post(rule_url+'/preview',headers=admin_headers,data=dict(rule=rule,**inputs))
            assert res.status==200
            return res.json()
        schedule['condition']['days']=[0]
        assert simulate(schedule,weekday=1,minute='05:59')['target'] is True
        assert simulate(schedule,weekday=1,minute='06:00')['target'] is False
        assert simulate(schedule,weekday=1,minute='22:00')['target'] is False
        compound=dict(output=output,additional=[extra],hold=2,interval=5,
            condition=dict(mode='compound',operator='or',terms=[
                dict(mode='sensor',point_id=p,low=27,high=30,on_high=True) for p in (pid,unknown)]))
        assert simulate(compound,values={pid:31,unknown:26})['target'] is True
        assert simulate(compound,values={pid:28,unknown:26})['target'] is None
        compound['condition']['operator']='and'
        assert simulate(compound,values={pid:31,unknown:26})['target'] is False
        assert simulate(compound,values={pid:31,unknown:32},elapsed=1)['wait']==1
        expect(box.locator('.autoRule')).to_have_count(0,timeout=10000)
        expect(box.locator(".outputLine")).to_have_count(2,timeout=10000)
        box.get_by_text('자동제어 규칙 추가',exact=True).click()
        box.get_by_label('제어 출력').select_option('relay1')
        box.get_by_role('checkbox',name='보조 팬 · relay2',exact=True).check()
        box.get_by_role('button',name='센서 조건 추가').click()
        for i,point in enumerate((pid,unknown)):
            box.locator(f'select[name=point{i}]').select_option(point)
            box.locator(f'input[name=low{i}]').fill('27')
            box.locator(f'input[name=high{i}]').fill('30')
            box.locator(f'select[name=direction{i}]').select_option('high')
            box.locator(f'input[name=value{i}]').fill('31')
        box.locator('input[name=hold]').fill('2')
        box.get_by_role('button',name='조건 시험').click()
        expect(box.locator('.simulation [role=status]')).to_contain_text('2초 더 지속 시 켜기')
        assert rules()==[] and command_history()==before
        assert group_poll()==[]
        box.get_by_role('button',name='규칙 저장').click()
        expect(box.locator('.autoRule')).to_contain_text('보조 팬')
        assert page.request.post(rule_url,headers=admin_headers,data={**schedule,'output':extra}).status==409
        box.get_by_role('button',name='규칙 활성화').click()
        expect(box.get_by_role('button',name='규칙 중지')).to_be_visible()
        assert update_sensor(32)==200
        def second(value):
            packet=unknown_packet(unknown)
            packet['readings'][0]['value']=value
            assert send(new_token,packet)==200
        second(31)
        assert group_poll()==[]
        page.wait_for_timeout(1100)
        second(28)
        assert group_poll()==[]
        second(31)
        assert group_poll()==[]
        page.wait_for_timeout(1100)
        assert group_poll()==[]
        page.wait_for_timeout(1150)
        batch=group_poll()
        assert len(batch)==2 and {cmd['channel'] for cmd in batch}=={'relay1','relay2'}
        for cmd in batch:
            assert cmd['desired'] is True
            assert device(cmd['command_id']+'/result',dict(actual=True)).status==200
        assert group_poll()==[]
        assert page.request.post(control,headers=admin_headers,data={**order(),**extra}).status==200
        assert not rules()[0]['enabled']
        # Reopen the paused group from the form editor, change its graph, and verify persistence.
        queued,=group_poll()
        assert device(queued['command_id']+'/result',dict(actual=True)).status==200
        previous=rules()[0]['version']
        before_graph=command_history()
        box.get_by_role('button',name='흐름 편집').click()
        canvas=page.get_by_role('dialog',name='자동제어 흐름')
        expect(canvas.locator('.flowNode')).to_have_count(6)
        canvas.get_by_label('센서 1 보내기 단자',exact=True).click()
        canvas.get_by_label('조건 받기 단자',exact=True).click()
        canvas.get_by_role('button',name='흐름 저장').click()
        expect(canvas.get_by_role('alert')).to_contain_text('연결되지 않은')
        canvas.get_by_label('센서 1 보내기 단자',exact=True).click()
        canvas.get_by_label('조건 받기 단자',exact=True).click()
        canvas.get_by_label('조건 결합').select_option('or')
        for i,v in enumerate(('31','25')):
            canvas.get_by_label('시험값',exact=True).nth(i).fill(v)
        canvas.get_by_label('시험 경과 (초)').fill('3')
        canvas.get_by_role('button',name='흐름 시험').click()
        expect(canvas.get_by_role('status')).to_contain_text('켜기')
        handle=canvas.locator('[data-node=logic] .handle')
        handle.scroll_into_view_if_needed()
        rect=handle.bounding_box()
        page.mouse.move(rect['x']+60,rect['y']+12)
        page.mouse.down()
        page.mouse.move(rect['x']+60,rect['y']+47,steps=6)
        page.mouse.up()
        expect(canvas.locator('[data-node=logic]')).to_have_css('top','265px')
        shot('11-rule-canvas')
        assert group_poll()==[]
        canvas.get_by_role('button',name='흐름 저장').click()
        expect(canvas).to_have_count(0)
        saved_rule=rules()[0]
        assert not saved_rule['enabled'] and saved_rule['version']!=previous
        assert saved_rule['config']['condition']['operator']=='or'
        assert saved_rule['config']['layout'][2]['y']==265
        assert page.request.put(rule_url+'/'+previous,headers=admin_headers,data=compound).status==409
        expect(box.locator('.autoRule')).to_contain_text(' OR ')
        box.get_by_role('button',name='흐름 편집').click()
        expect(canvas.locator('[data-node=logic]')).to_have_css('top','265px')
        canvas.get_by_role('button',name='편집기 닫기').click()
        assert change_rule('delete',saved_rule['version']).status==200
        expect(box.locator('.autoRule')).to_have_count(0,timeout=10000)
        expect(box.locator(".outputLine")).to_have_count(2,timeout=10000)
        box.get_by_role('button',name='시각적 규칙 만들기').click()
        canvas.get_by_label('흐름 입력').select_option('time')
        canvas.get_by_label('출력 선택 1').select_option('relay1')
        canvas.get_by_role('button',name='+ 출력',exact=True).click()
        canvas.get_by_label('출력 선택 2').select_option('relay2')
        canvas.get_by_label('타이머 보내기 단자',exact=True).click()
        canvas.get_by_label('출력 2 받기 단자',exact=True).click()
        canvas.get_by_role('button',name='흐름 시험').click()
        expect(canvas.get_by_role('status')).to_contain_text('켜기')
        assert group_poll()==[]
        canvas.get_by_role('button',name='흐름 저장').click()
        expect(canvas).to_have_count(0)
        assert rules()[0]['config']['condition']['mode']=='schedule'
        assert command_history()==before_graph and group_poll()==[]
        # Facility dashboard: shared layout, revision conflict and scoped controls.
        board_url=origin+'/api/v1/manage/inventory/boards'
        assert page.request.get(board_url,headers={'X-Actor':'reader-a','X-Admin-Key':key_a}).status==403
        facilities=page.request.get(board_url,headers=admin_headers).json()
        fa,fb=[str(next(f['id'] for f in facilities if f['customer']==company))
               for company in ('고객 A','고객 B')]
        def board_read(facility):
            res=page.request.get(board_url+'/'+facility,headers=admin_headers)
            assert res.status==200, res.status
            return res.json()
        assert board_read(fb)['points']==[]
        assert page.request.put(board_url+'/'+fb,headers=admin_headers,
            data=dict(revision=0,widgets=[dict(kind='chart',target=pid)])).status==422
        assert update_sensor(25.3)==200
        assert group_poll()==[]
        click('사업장 관제')
        page.get_by_label('관제 사업장').select_option(fa)
        click('관제 화면 편집')
        def add_widget(kind,target,title):
            page.get_by_label('위젯 종류').select_option(kind)
            if target:
                page.get_by_label('연결 대상').select_option(target)
            page.get_by_label('표시 이름').fill(title)
            click('위젯 추가')
        add_widget('temperature',pid,'관제 온도')
        add_widget('gauge',pid,'온도 게이지')
        add_widget('chart',pid,'온도 변화')
        add_widget('alarms','','사업장 경보')
        add_widget('control','gw-02/relay1','관제 환기')
        expect(page.locator('.bdCard')).to_have_count(5)
        expect(page.locator('.bdControl button').first).to_be_disabled()
        page.locator('.bdCard').nth(1).get_by_role('button',name='앞으로 이동').click()
        page.locator('.bdCard').first.get_by_role('button',name='넓게').click()
        click('배치 저장')
        expect(page.get_by_text('관제 화면 저장 완료',exact=True)).to_be_visible()
        saved_board=board_read(fa)
        assert saved_board['widgets'][0]['wide'] and saved_board['widgets'][0]['kind']=='gauge'
        assert len(next(p['samples'] for p in saved_board['points'] if p['point_id']==pid))>1
        assert page.request.put(board_url+'/'+fa,headers=admin_headers,
            data=dict(revision=0,widgets=[])).status==409
        page.get_by_label('관제 사업장').select_option(fb)
        expect(page.locator('.bdCard')).to_have_count(0)
        assert group_poll()==[]
        page.get_by_label('관제 사업장').select_option(fa)
        expect(page.locator('.bdCard').first.locator('h3')).to_have_text('온도 게이지')
        expect(page.locator('.bdTrend')).to_be_visible()
        assert update_sensor(26.1)==200
        expect(page.locator('.bdValue').first).to_contain_text('26.1',timeout=11000)
        shot('12-facility-board')
        click('켜기')
        page.get_by_label('제어 사유').fill('관제 화면 모의 시험')
        click('명령 전송 확정')
        expect(page.get_by_text('명령 접수 · 장비 응답을 확인하세요.')).to_be_visible()
        board_command,=group_poll()
        assert board_command['channel']=='relay1' and board_command['desired']
        assert device(board_command['command_id']+'/result',dict(actual=True)).status==200
        click('지금 갱신')
        expect(page.locator('.bdControl')).to_contain_text('켜기 성공')
        page.set_viewport_size({'width':390,'height':850})
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
        page.set_viewport_size({'width':1440,'height':960})
        click('센서 관리')
        page.get_by_text('장비 프로파일 · 데이터 변환',exact=True).click()
        click('+ 프로파일 만들기')
        pane=page.locator('.profiles')
        pane.get_by_label('제조사').fill('모의제조사')
        pane.get_by_label('모델명').fill('Env-3')
        pane.get_by_label('배율').first.fill('0.1')
        pane.get_by_label('보정값').first.fill('-1')
        click('+ 측정 항목')
        last=pane.locator('.profileMetric').last
        last.get_by_label('항목 코드').fill('delta')
        last.get_by_label('항목명').fill('온도차')
        last.get_by_label('원본 경로').fill('env.temp')
        last.get_by_label('연산').select_option('subtract')
        last.get_by_label('두 번째 경로').fill('env.ref')
        last.get_by_label('배율').fill('0.1')
        raw='{"env":{"temp":245,"rh":57,"ref":220}}'
        pane.locator('textarea').fill(raw)
        click('변환 시험')
        expect(pane.locator('.converted')).to_contain_text('온도 23.5 degC')
        expect(pane.locator('.converted')).to_contain_text('온도차 2.5 degC')
        shot('13-device-profile')
        click('프로파일 저장')
        expect(pane.get_by_text('프로파일 v1 저장 완료')).to_be_visible()
        click('장비 추가')
        pane.get_by_label('장비 ID (3구간)').fill('farm.test.env')
        pane.get_by_label('장비 표시명').fill('환경장비')
        pane.get_by_label('등록과 동시에 시험 수집 시작').check()
        click('장비 및 항목 등록')
        secret=pane.locator('.profileSecret code').inner_text()
        click('장비 키 저장 완료')
        profile_api=origin+'/api/v1/manage/sensors/profiles'
        def profile_post(path,payload):
            return page.request.post(profile_api+path,headers=admin_headers,data=payload)
        def push_device(body,token,mid):
            return page.request.post(origin+'/api/v1/devices/farm.test.env/push',data=body,
                headers={'Content-Type':'application/json','X-Device-Key':token,'X-Message-ID':mid})
        msg=str(uuid4())
        assert push_device(raw,'invalid',msg).status==401
        assert push_device('{"env":{"temp":245}}',secret,msg).status==422
        assert push_device(raw,secret,msg).json()['count']==3
        assert push_device(raw,secret,msg).status==200
        assert push_device(raw.replace('245','2450'),secret,msg).status==409
        def verify_profile(prefix):
            for _ in range(20):
                all_points=page.request.get(sensors_url,headers=admin_headers).json()['points']
                actual={p['point_id'].split('.')[-1]:p['value'] for p in all_points if p['point_id'].startswith(prefix+'.')}
                if actual==dict(temp=23.5,rh=57,delta=2.5):
                    return
                page.wait_for_timeout(300)
            raise AssertionError(actual)
        verify_profile('farm.test.env')
        profile=page.request.get(profile_api,headers=admin_headers).json()['profiles'][0]
        template=profile['config']
        template['protocol']='mqtt'
        rev_path='?profile_id='+str(profile['id'])+'&revision=1'
        assert profile_post(rev_path,template).json()['revision']==2
        assert profile_post(rev_path,template).status==409
        assert push_device(raw,secret,str(uuid4())).status==200
        deploy_path='/'+str(profile['id'])+'/deploy'
        topic='farm/converted'
        device_spec=dict(prefix='farm.test.mqtt',name='프로파일 구독',topic=topic,revision=2,testing=True)
        assert profile_post(deploy_path,{**device_spec,'topic':'outside/test'}).status==422
        assert profile_post(deploy_path,device_spec).status==200
        wait_subscription(True)
        publish(raw)
        verify_profile('farm.test.mqtt')
        rotated_device=profile_post('/devices/farm.test.env/rotate',{}).json()['token']
        assert push_device(raw,secret,str(uuid4())).status==401
        assert push_device(raw,rotated_device,str(uuid4())).status==200
        modbus=dict(manufacturer='모의제조사',model='M-2',protocol='modbus',interval_s=5,
            metrics=[dict(code='temp',label='온도',unit='degC',register=0,conversion=dict(factor=0.1)),
                     dict(code='rh',label='습도',unit='%',register=1)])
        mod_id=profile_post('',modbus).json()['id']
        mod_path='/'+str(mod_id)+'/deploy'
        mod_spec=dict(prefix='farm.test.rtu',name='모의 레지스터',revision=1)
        assert profile_post(mod_path,{**mod_spec,'address':101}).status==422
        assert len(profile_post(mod_path,{**mod_spec,'address':100}).json()['points'])==2
        browser.close()


if __name__ == '__main__':
    if os.environ.get('GITHUB_ACTIONS') != 'true':
        raise SystemExit('Run in isolated GitHub Actions only')
    check()

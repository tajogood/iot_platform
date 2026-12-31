import {Tenants} from './Tenants'
import {Team,SessionGate} from './Team'
import {LiveQuality} from './LiveQuality'
import { Board } from './Board'
import { Inventory } from './Inventory'
import { Monitor } from './Monitor'
import { Gateways } from './Gateways'
import { Icon, Showcase } from './Showcase'
import { Console, tabs } from './Console'
import { Alerts } from './Alerts'
import { Energy } from './Energy'
import { Devices } from './Devices'
import * as React from 'react'
import { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import * as echarts from 'echarts/core'
import { LineChart } from 'echarts/charts'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
echarts.use([LineChart, GridComponent, TooltipComponent, CanvasRenderer])
import './style.css'
import './dashboard.css'

type Row = {
  corrected: boolean
  ts: string
  value: number | null
  quality: 'good' | 'comm_error' | 'stale' | 'out_of_range'
}
const clock = new Intl.DateTimeFormat('ko-KR', {
  timeZone: 'Asia/Seoul',
  hourCycle: 'h23',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
})
function time(ts: string) {
  return clock.format(new Date(ts))
}

function Trend({ rows }: { rows: Row[] }) {
  const node = useRef<HTMLDivElement>(null)
  const chart = useRef<echarts.ECharts | null>(null)
  useEffect(() => {
    const c = echarts.init(node.current!)
    chart.current = c
    const resize = () => c.resize()
    window.addEventListener('resize', resize)
    return () => {
      window.removeEventListener('resize', resize)
      c.dispose()
    }
  }, [])
  useEffect(() => {
    chart.current?.setOption({
      animation: false,
      grid: { left: 44, right: 32, top: 16, bottom: 34 },
      tooltip: { trigger: 'axis' },
      xAxis: {
        type: 'category',
        data: rows.map((r) => time(r.ts)),
        boundaryGap: false,
        axisLabel: { color: '#647771', hideOverlap: true },
        axisLine: { show: false },
        axisTick: { show: false },
      },
      yAxis: { type: 'value', scale: true, splitNumber: 4, splitLine: { lineStyle: { color: '#e4ece9' } } },
      series: [
        {
          name: '전력 (kW)',
          type: 'line',
          step: 'end',
          symbolSize: 5,
          showSymbol: rows.length < 12,
          data: rows.map((r) => r.value),
          color: '#008873',
          areaStyle: {
            color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
              { offset: 0, color: '#65d4b580' },
              { offset: 1, color: '#65d4b505' },
            ]),
          },
        },
      ],
    })
  }, [rows])
  return <div ref={node} style={{ height: 260 }} aria-label="최근 전력 추이" />
}

function App() {
  const [tab, select] = useState(new URLSearchParams(location.search).get('demo') === '1' ? 10 : 0)
  useEffect(() => {
    const button = document.querySelector<HTMLElement>('nav [aria-current]')
    if (button && window.innerWidth <= 1100) button.parentElement!.scrollLeft = button.offsetLeft - 20
  }, [tab])
  function navigate(i: number) {
    select(i)
    const url = new URL(location.href)
    if (i === 10) url.searchParams.set('demo', '1')
    else url.searchParams.delete('demo')
    history.replaceState(null, '', url)
    window.scrollTo(0, 0)
  }
  return (
    <div className="shell">
      <nav>
        <div className="brand">
          <svg width="32" height="32" viewBox="0 0 32 32">
            <path fill="#50e1bc" d="M2 24L14 3h6L8 24zm10 0L23 6l4 7-7 11zM2 27h28v3H2z" />
          </svg>
          LARIX
        </div>
        {[0,14,12,1,2,3,4,5,13,11,6,16,15,7,8,9,10].map(i => {
          const name = i===16?'고객사 관리':i===15?'사용자 권한':i===14?'사업장 관제':i===13?'사업장 관리':i===12?'수신 모니터':i===11?'게이트웨이 관리':i===10?'전시관 시연':tabs[i]
          return (
          <React.Fragment key={name}>
            {[0, 4, 13, 10].includes(i) && (
              <div className="group">
                {
                  (
                    { 0: '모니터링', 4: '운영 대응', 13: '장비 관리', 10: '시뮬레이션' } as Record<
                      number,
                      string
                    >
                  )[i]
                }
              </div>
            )}
            <button aria-current={tab === i ? 'page' : undefined} onClick={() => navigate(i)}>
              <Icon n={i===16?0:i===15?9:i===14?0:i===13?0:i===12?7:i===11?9:i} />
              {name}
            </button>
          </React.Fragment>
        )})}
      </nav>
      <main>
        <header>
          <b>
            LARIX IoT <small> / 장비 운영</small>
          </b>
          <span>모의 자료</span>
        </header>
        <div className="pageTitle">
          <h1>{tab === 16 ? '고객사 관리' : tab === 15 ? '사용자 권한' : tab === 14 ? '사업장 관제' : tab === 13 ? '사업장 관리' : tab === 12 ? '수신 모니터' : tab === 11 ? '게이트웨이 관리' : tab === 10 ? '전시관 시연' : tab === 0 ? '통합 현황' : tabs[tab]}</h1>
          <button onClick={() => navigate(tab === 10 ? 0 : 10)}>
            <Icon n={tab === 10 ? 0 : 10} />
            {tab === 10 ? '현황으로 복귀' : '시연 모드'}
          </button>
        </div>
        {tab === 16 ? <Tenants/> : tab === 15 ? <Team/> : tab === 7 ? <LiveQuality reports={<Live tab={7}/>}/> : tab === 14 ? <Board/> : tab === 13 ? <Inventory/> : tab === 12 ? <Monitor/> : tab === 11 ? <Gateways/> : tab === 10 ? (
          <>
            <div className="demoNote">시연 전용 · 가상 전시관 4개 공간 · 수집 기록과 분리됨</div>
            <Showcase />
          </>
        ) : (
          <Live tab={tab} />
        )}
        <footer>법정 소방설비의 경보를 따르세요.</footer>
      </main>
    </div>
  )
}

function Live({ tab }: { tab: number }) {
  const [rows, setRows] = useState<Row[]>([])
  const [failed, setFailed] = useState(false)
  const [now, setNow] = useState(Date.now())
  useEffect(() => {
    if (tab !== 0) return
    let active = true
    async function poll() {
      try {
        const response = await fetch('/local/current', {
          cache: 'no-store',
          signal: AbortSignal.timeout(2500),
        })
        if (!response.ok) throw Error()
        const data = await response.json()
        if (active) {
          setRows(data.readings)
          setFailed(false)
        }
      } catch {
        if (active) setFailed(true)
      }
      if (active) {
        setNow(Date.now())
        setTimeout(() => {
          if (active) void poll()
        }, 500)
      }
    }
    void poll()
    return () => {
      active = false
    }
  }, [tab])
  const last = rows.at(-1)
  const status = failed
    ? '서버 연결 실패'
    : !last
      ? '수신 대기'
      : now - Date.parse(last.ts) > 5000
        ? '자료 지연'
        : last.quality === 'stale'
          ? '자료 지연'
          : last.quality === 'out_of_range'
            ? '측정 범위 초과'
            : last.quality === 'comm_error'
              ? '전력계 통신 실패'
              : '정상 수신'
  const valid = status === '정상 수신'
  const values = rows.flatMap((r) => (r.value === null ? [] : [r.value]))
  return (
    <div className={tab === 0 ? 'overview' : ''}>
      <Console key={tab} tab={tab} />
      {tab === 0 && (
        <>
          <div className="powerCard">
            <article>
              <div className="top">
                제1전시실 · 냉난방 <strong className={valid ? 'ok' : ''}>{status}</strong>
              </div>
              <div className="number">
                <output data-ts={last?.ts}>{valid ? last?.value?.toFixed(2) : '—'}</output> kW
              </div>
              {last?.corrected ? '보정 · ' : ''}마지막 측정　{last ? time(last.ts) + ' KST' : '—'}
            </article>
            <aside>
              <b>전력계 정보</b>
              <p>
                수집 장치 <b>GW-01</b>
              </p>
              <p>
                통신 방식 <b>Modbus TCP</b>
              </p>
              <p>
                수집 주기 <b>1초</b>
              </p>
            </aside>
          </div>
          <div className="panel chart">
            <div className="top">
              <b>최근 전력 추이</b>
              <small>최근 60건 · kW</small>
            </div>
            <Trend rows={rows} />
            <small>
              {values.length
                ? '최저 ' +
                  Math.min(...values).toFixed(2) +
                  ' kW　 /　 최고 ' +
                  Math.max(...values).toFixed(2) +
                  ' kW'
                : '정상 자료 없음'}
            </small>
          </div>
          <Devices />
          <Alerts />
          <Energy />
        </>
      )}
      {tab === 1 && <Energy />}
      {(tab === 4 || tab === 9) && <Alerts initialSettings={tab === 9} />}
    </div>
  )
}
createRoot(document.getElementById('root')!).render(<SessionGate><App /></SessionGate>)

import {Diagnostics} from './Diagnostics'
import {useDevices} from './DeviceTree'
import {RegisterFormat,describe} from './RegisterFormat'
import { Profiles } from './Profiles'
import { Discovery, type Candidate } from './Discovery'
import { Bulk } from './Bulk'
import * as React from 'react'
import { useState, useEffect } from 'react'
import { Thresholds } from './Thresholds'
import { Advice } from './Advice'
import { Devices } from './Devices'

export const tabs = [
  '현황',
  '에너지',
  '환경과 안전',
  '전시·관람객',
  '알림',
  '절약 안내',
  '센서 관리',
  '데이터 품질',
  '보고서',
  '관리',
]
type Item = Record<string, any>
const states: Record<string, string> = {
  registered: '등록',
  testing: '시험 중',
  operating: '운영',
  maintenance: '점검 중',
  disabled: '사용 중지',
}
const kst = (t = Date.now()) => new Date(t + 32400000).toISOString().slice(0, 16)
const when = (s: string) => (s ? kst(Date.parse(s)).replace('T', ' ') : '—')
const today = kst().slice(0, 10)
const space = (id: string) => id.split('.')[1].replace(/^exhibition(\d+)$/, '제$1전시실')
const useName = (id: string) => id.split('.')[2].replace('hvac', '냉난방').replace('projector', '프로젝터')
function Table({ cols, rows }: { cols: string[]; rows: any[][] }) {
  return (
    <div className="scroll">
      <table>
        <thead>
          <tr>
            {cols.map((c) => (
              <th key={c}>{c}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              {r.map((x, j) => (
                <td key={j}>{x ?? '—'}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {!rows.length && <p>표시할 기록이 없습니다.</p>}
    </div>
  )
}
function reading(r: Item) {
  if (r.state !== 'operating') return states[r.state]
  if (r.quality !== 'good' || r.value == null) return '통신 확인'
  if (Date.now() - Date.parse(r.ts) > 3000 * (r.unit === 'bool' ? 10 : Number(r.period))) return '자료 지연'
  if (r.unit === 'bool')
    return r.point_id.endsWith('.door') ? (r.value ? '열림' : '닫힘') : r.value ? '신호 감지' : '정상'
  return r.value + ' ' + r.unit
}

export function Console({ tab }: { tab: number }) {
  const [points, set] = useState<Item[]>([]),
    [summary, show] = useState<Item>({})
  const [month, pick] = useState(today.slice(0, 7)),
    [comparison, compare] = useState<Item[]>([])
  const [usage, monthly] = useState<Item[]>([])
  const [error, fail] = useState('')
  useEffect(() => {
    if ([4, 5, 6, 7, 8].includes(tab)) return
    let live = true
    async function refresh() {
      try {
        const load = async (path: string) => {
          const r = await fetch('/local/' + path, { signal: AbortSignal.timeout(5000) })
          if (!r.ok) throw Error()
          return r.json()
        }
        const [p, s, c, health] = await Promise.all([
          load('points'),
          load('overview'),
          tab === 1 ? load('comparison?month=' + month + '-01') : [],
          tab === 9 ? load('platform') : null,
        ])
        if (live) {
          set(p.filter(Boolean))
          show({...s,health})
          compare(c.power || [])
          monthly(c.usage || [])
          fail('')
        }
      } catch {
        if (live) {
          fail('서버 연결을 확인하세요')
          show({})
          set([])
          compare([])
          monthly([])
        }
      }
      if (live)
        setTimeout(
          () => {
            if (live) void refresh()
          },
          tab === 2 ? 2000 : 5000,
        )
    }
    void refresh()
    return () => {
      live = false
    }
  }, [month, tab])
  if (tab === 4) return null
  if (tab === 5) return <Advice />
  if ([6, 7, 8].includes(tab)) return <Manage tab={tab} />
  const list = points.filter((r) =>
    tab === 2
      ? ['degC', '%', 'ppm', 'ug/m3', 'bool'].includes(r.unit)
      : tab === 3
        ? ['projector', 'exhibit'].includes(r.point_id.split('.')[2]) || r.unit === 'count'
        : true,
  )
  const latest = Math.max(...points.map((r) => Date.parse(r.ts)))
  const previous = new Date(Date.parse(month + '-01') - 86400000).toISOString().slice(0, 7)
  const power = (id: string, m: string) => comparison.find((r) => r.point_id === id && r.period === m)?.kw
  return (
    <div className="console">
      {error && <p role="alert">{error}</p>}
      {tab === 0 && (
        <div className="summary">
          <div>
            오늘 사용량 · 유효 {summary.minutes ?? 0}분
            <b>{summary.kwh == null ? '—' : Number(summary.kwh).toFixed(2)} kWh</b>
          </div>
          <div>
            미종료 알림<b>{summary.alerts ?? '—'} 건</b>
          </div>
          <div>
            최근 측정 · 한국 시간<b>{isFinite(latest) ? kst(latest).slice(11) : '—'}</b>
          </div>
        </div>
      )}
      {[0, 2, 3].includes(tab) && (
        <div className="panel">
          <b>공간별 측정 상태</b>
          <Table
            cols={['공간', '측정 항목', '현재 상태', '측정 시각']}
            rows={list.map((r) => [space(r.point_id), r.name, reading(r), when(r.ts)])}
          />
          {tab === 2 && (
            <small>
              온습도 · 공기질 · 누수 · 화재수신기 · 출입문 중 측정 이력이 있는 항목만 표시합니다. 미등록
              항목은 상태를 확인할 수 없습니다.
            </small>
          )}
          {tab === 3 && (
            <>
              <h3>오늘 시간대별 관람객 · 최대 인원</h3>
              <Table
                cols={['시간', '공간', '인원']}
                rows={(summary.visitors || []).map((v: Item) => [
                  when(v.bucket),
                  space(v.point_id),
                  v.maximum,
                ])}
              />
            </>
          )}
        </div>
      )}
      {tab === 1 && (
        <div className="panel">
          <b>공간·용도별 월평균 전력</b>
          <label>
            비교 기준 월
            <input
              type="month"
              value={month}
              onChange={(e) => {
                if (e.target.value) pick(e.target.value)
              }}
            />
          </label>
          <Table
            cols={['공간', '용도', previous + ' (kW)', month + ' (kW)', '전월 대비']}
            rows={Array.from(
              new Set(comparison.filter((r) => [month, previous].includes(r.period)).map((r) => r.point_id)),
            ).map((id) => {
              const a = power(id, previous),
                b = power(id, month)
              return [
                space(id),
                useName(id),
                a?.toFixed(2),
                b?.toFixed(2),
                a > 0 && b != null ? ((b / a - 1) * 100).toFixed(1) + '%' : '—',
              ]
            })}
          />
          <small>수신한 값의 평균입니다. 진행 중인 달은 부분 집계입니다.</small>
          <h3>월별 냉난방 사용량 · 최근 13개월</h3>
          <Table
            cols={['월', '유효 사용량', '유효 시간', '사용량 추이']}
            rows={usage.map((r) => [
              r.period,
              r.kwh == null ? '—' : Number(r.kwh).toFixed(2) + ' kWh',
              (r.minutes / 60).toFixed(1) + '시간',
              r.kwh != null ? (
                <meter min={0} max={Math.max(1, ...usage.map((x) => Number(x.kwh)))} value={Number(r.kwh)} />
              ) : null,
            ])}
          />
        </div>
      )}
      {tab === 9 && (
        <>
          <div className="panel">서버 · {summary.now ? '연결됨 ' + when(summary.now) : '응답 대기'}
          {summary.health?.ok && <p>플랫폼 감시 정상</p>}
          {summary.health?.messages.map((message:string)=><p key={message} className="alarm">{message}</p>)}</div>
          <Devices />
          <Manage tab={tab} />
        </>
      )}
    </div>
  )
}

function Manage({ tab }: { tab: number }) {
  const [manual, setManual] = useState(tab !== 6)
  const [issued,issue] = useState<{pid:string,token:string}>()
  const endpoint = (pid:string) => location.origin+'/api/v1/sensors/'+pid+'/push'
  const [limits,showLimits]=useState(false)
  const [editing, setEditing] = useState(false)
  const [actor, A] = useState(''),
    [key, K] = useState(''),
    [message, M] = useState(''),
    [busy, B] = useState(false)
  const [start, S] = useState(today.slice(0, 8) + '01'),
    [end, E] = useState(today),
    [kind, T] = useState('energy')
  const [data, D] = useState<Item>(),
    [id, I] = useState(''),
    [history, H] = useState<Item>()
  const [candidate,selectCandidate]=useState<Candidate>()
  const [action, U] = useState('probe'),
    [source, F] = useState('modbus')
  const [group, G] = useState('sensor'),
    [interval, V] = useState('month')
  const params = '?start=' + start + '&end=' + end
  async function api(path: string, method = 'GET', body?: Item, file?: string) {
    if (manual && (!actor || !key || !/^[\w.-]+$/.test(actor)))
      throw Error('영문·숫자 작업자 ID와 관리자 키를 입력하세요')
    const res = await fetch('/api/v1/manage/' + path, {
      method,
      headers: manual
        ? { 'X-Actor': actor, 'X-Admin-Key': key, 'Content-Type': 'application/json' }
        : { 'X-Sensor-Console': '1', 'Content-Type': 'application/json' },
      body: body ? JSON.stringify(body) : undefined,
    })
    if (!res.ok) {
      if (!manual && [401,403].includes(res.status)) {
        issue(undefined)
        setManual(true)
        D(undefined)
        setEditing(false)
        throw Error('센서 관리는 관리자 권한이 필요합니다. 관리자 계정으로 조회하세요.')
      }
      const err = await res.json()
      throw Error(typeof err.detail === 'string' ? err.detail : '입력값과 센서 주소·단위를 확인하세요')
    }
    if (file) {
      const link = document.createElement('a')
      link.href = URL.createObjectURL(await res.blob())
      link.download = 'demo-' + kind + '-' + start + '-' + end + '.' + file
      link.click()
      setTimeout(() => URL.revokeObjectURL(link.href), 20000)
      return
    }
    return res.json()
  }
  async function run(task: () => Promise<void>) {
    M('')
    B(true)
    try {
      await task()
    } catch (e) {
      M((e as Error).message)
    } finally {
      B(false)
    }
  }
  const nav=useDevices(data?.layout,data?.gateways||[],data?.points||[])
  const gateway=data?.gateways?.find((g:Item)=>g.gateway_id===nav.selected.gid&&g.enabled&&g.protocol!=='MQTT')
  async function load() {
    const result =
      tab === 9
        ? { activity: await api('operators') }
        : await api(
            tab === 6
              ? 'sensors'
              : tab === 7
                ? 'quality' + params + '&group=' + group + '&interval=' + interval
                : tab === 9
                  ? 'operators'
                  : 'reports/' + kind + params,
          )
    if(tab===6){
      const headers:Record<string,string>=manual?{'X-Actor':actor,'X-Admin-Key':key}:{'X-Sensor-Console':'1'}
      result.layout=await fetch('/api/v1/manage/inventory',{headers,cache:'no-store',signal:AbortSignal.timeout(10000)})
        .then(r=>r.ok?r.json():undefined).catch(()=>undefined)
    }
    D(result)
    if (tab === 6) {
      setEditing(false)
      showLimits(false)
      I('')
      H(undefined)
      U('probe')
    }
  }
  useEffect(() => {
    if (tab === 6) void run(load)
  }, [tab])
  const sensor = data?.points?.find((r: Item) => r.point_id === id)
  const path = 'sensors/' + id
  async function save(form: HTMLFormElement) {
    const values = new FormData(form)
    const val = (k: string) => String(values.get(k) || '')
    const num = (k: string) => Number(val(k))
    if (tab === 7) {
      await api('corrections', 'POST', {
        point_id: val('point'),
        ts: val('ts'),
        value: num('value'),
        reason: val('reason'),
      })
      M('보정 기록 저장 완료')
      return
    }
    const spec = sensor?.spec || {
      point_id: val('point'),
      name: val('name'),
      source:(source==='direct'||source==='mqtt'||edge)?'push':source,
      ...(source==='mqtt'?{gateway_id:'_mqtt',topic:val('topic'),value_path:val('value_path')}:{}),
      ...(source==='direct'?{gateway_id:'_direct',value_path:val('value_path')}:{}),
      ...(edge?{edge:{driver:source.slice(5),link:val('edgeLink'),channel:num('channel'),...(val('data_type')?{data_type:val('data_type'),byte_order:val('byte_order')}:{}),device:val('device')?num('device'):1,...(source==='edge-rtu'?{function:num('function')}:{}),topic:val('edgeTopic'),multiplier:num('multiplier')}}:{}),
      ...(source==='push'||edge?{gateway_id:val('gateway')} : {}),
      address: num('address'),
      unit: val('unit'),
      interval_s: num('period'),
      scale: push?1:num('scale'),
    }
    if (action === 'probe') {
      const result = await api('probe', 'POST', spec)
      M(result.ok ? '시험값 ' + result.reading.value + ' ' + spec.unit : '시험 실패 · 통신 주소를 확인하세요')
      return
    }
    if (!sensor) {
      const result=await api('sensors', 'POST', spec)
      if(result.token)issue({pid:spec.point_id,token:result.token})
    }
    else {
      const revision = sensor.revision
      const safety =
        spec.source === 'contact' && ['maintenance', 'replace', 'testing', 'disabled'].includes(action)
      if (safety && !window.confirm(spec.name + ' 신호의 알림이 중단됩니다. 안전 조치를 확인하셨습니까?'))
        return
      if (action === 'resume') await api(path + '/resume?revision=' + revision, 'POST')
      else if (action === 'replace')
        await api(path + '/replace', 'POST', {
          revision,
          old_serial: spec.serial,
          new_serial: val('serial'),
          confirm_safety: safety,
          ...(spec.unit === 'kWh' ? { last_value: num('last'), first_value: num('first') } : {}),
        })
      else
        await api(path, 'PUT', {
          revision,
          reason: val('reason'),
          confirm_safety: safety,
          ...(action === 'restore' ? { restore: num('revision') } : { state: action }),
          ...(action === 'maintenance' ? { until: val('until') + ':00+09:00' } : {}),
          ...(action === 'operating'
            ? { field_value: num('field'), screen_value: num('screen'), verified: true }
            : {}),
        })
    }
    await load()
    if(!sensor)nav.reset()
    M('설정 저장 완료')
  }
  const direct = sensor?sensor.spec.gateway_id==='_direct':source==='direct'
  const mqtt = sensor?sensor.spec.gateway_id==='_mqtt':source==='mqtt'
  const edge = !sensor && source.startsWith("edge-")
  const push = edge || mqtt || direct || (sensor?.spec.source ?? source)==='push'
  const options = !sensor
    ? push ? ['register'] : ['probe', 'register']
    : sensor.state === 'maintenance'
      ? push ? ['resume'] : ['probe', 'resume']
      : [
          ...(push?[]:['probe']),
          'restore',
          'replace',
          ...(sensor.state === 'disabled' ? [] : ['disabled']),
          ...(sensor.state === 'operating'
            ? ['maintenance', 'testing']
            : sensor.state === 'testing'
              ? ['operating']
              : ['testing']),
        ]
  const labels: Record<string, string> = {
    ...states,
    register: '신규 등록',
    probe: '시험 읽기',
    restore: '설정 되돌리기',
    replace: '기기 교체',
    maintenance: '점검 시작',
    resume: '점검 종료',
    testing: '시험 전환',
    operating: '운영 전환',
  }
  const input = (title: string, name: string, type = 'text', initial?: string) => (
    <label>
      {title}
      <input
        required
        type={type}
        name={name}
        step={type === 'number' ? 'any' : undefined}
        defaultValue={initial}
      />
    </label>
  )
  function manage(r:Item){
    return run(async () => {
                    const h = await api('sensors/' + r.point_id + '/history')
                    I(r.point_id)
                    showLimits(false)
                    H(h)
                    setEditing(true)
                    M('')
                    U(r.source==='push'?(r.state==='maintenance'?'resume':r.state==='testing'?'operating':r.state==='operating'?'maintenance':'testing'):'probe')
                  })
  }
  const visible:Item[]=(data?.points||[]).filter((r:Item)=>nav.ids.has(r.point_id))
  const treeOpen=tab===6&&!!data
  return (
    <div className="panel alerts console">
      <div className={treeOpen?'dtGrid':undefined}>
      {treeOpen&&nav.tree(n=>{
        setEditing(false);showLimits(false);H(undefined);I('');M('')
        if(n.pid)void manage(data.points.find((r:Item)=>r.point_id===n.pid))
      },busy,async body=>{
        B(true);M('')
        try{
          await api('inventory/placements','PUT',body)
          await load()
        }finally{B(false)}
      })}
      <div>
      {treeOpen&&<div className="dtPath">{nav.selected.path.join(' / ')||'전체 장비'} · 센서 {visible.length}개</div>}
      {tab === 6 && <div className="sensorHead">
        <b>센서 목록 {data && '· ' + visible.length + '개'}</b>
        {!manual && <button disabled={busy} onClick={() => run(load)}>새로고침</button>}
        <button disabled={busy||!data} onClick={()=>{
          setEditing(false);H(undefined);M('');showLimits(true)
        }}>센서별 알림 기준</button>
        <button value="new" disabled={busy || !data || !!issued} onClick={() => {
          I('')
          H(undefined)
          M('')
          showLimits(false)
          selectCandidate(undefined)
          F(gateway?'push':'modbus')
          U(gateway?'register':'probe')
          setEditing(true)
        }}>+ 센서 등록</button>
      </div>}
      {manual && <>
      <b>{tab === 9 ? '사용자별 작업 기록' : tabs[tab]}</b>
      <div className="fields">
        <label>
          작업자 ID
          <input
            value={actor}
            onChange={(e) => {
              A(e.target.value)
              D(undefined)
              M('')
            }}
          />
        </label>
        <label>
          관리자 키
          <input
            type="password"
            autoComplete="off"
            value={key}
            onChange={(e) => {
              K(e.target.value)
              D(undefined)
              M('')
            }}
          />
        </label>
        {[7, 8].includes(tab) && (
          <>
            <label>
              시작일
              <input
                type="date"
                value={start}
                onChange={(e) => {
                  S(e.target.value)
                  D(undefined)
                }}
              />
            </label>
            <label>
              종료일
              <input
                type="date"
                value={end}
                onChange={(e) => {
                  E(e.target.value)
                  D(undefined)
                }}
              />
            </label>
            {tab === 7 && (
              <>
                <label>
                  집계 대상
                  <select
                    value={group}
                    onChange={(e) => {
                      G(e.target.value)
                      D(undefined)
                    }}
                  >
                    <option value="sensor">센서</option>
                    <option value="device">장비</option>
                    <option value="space">공간</option>
                    <option value="gateway">게이트웨이</option>
                    <option value="all">전체</option>
                  </select>
                </label>
                <label>
                  집계 단위
                  <select
                    value={interval}
                    onChange={(e) => {
                      V(e.target.value)
                      D(undefined)
                    }}
                  >
                    <option value="month">월</option>
                    <option value="day">일</option>
                    <option value="hour">시간</option>
                  </select>
                </label>
              </>
            )}
            {tab === 8 && (
              <label>
                보고서 종류
                <select
                  value={kind}
                  onChange={(e) => {
                    T(e.target.value)
                    D(undefined)
                  }}
                >
                  <option value="energy">에너지</option>
                  <option value="alerts">알림</option>
                  <option value="reception">수신률</option>
                </select>
              </label>
            )}
          </>
        )}
      </div>
      <button value="load" disabled={busy} onClick={() => run(load)}>
        조회
      </button>
      </>}
      {tab === 8 &&
        ['csv', 'xlsx'].map((f) => (
          <button
            key={f}
            disabled={busy}
            onClick={() => run(() => api('reports/' + kind + params + '&format=' + f, 'GET', undefined, f))}
          >
            {f === 'csv' ? 'CSV' : 'Excel'} 다운로드
          </button>
        ))}
      {[7, 8].includes(tab) && <p>한국 시간 기준 양 끝 날짜 포함 · 최대 31일</p>}
      {data && tab === 9 && (
        <>
          <p>계정 발급과 변경은 사용자 권한 메뉴에서 관리하세요.</p>
          <Table
            cols={['작업자', '기록 수', '최근 활동']}
            rows={data.activity.map((r: Item) => [r.actor, r.actions, when(r.last_action)])}
          />
        </>
      )}
      {data && tab === 8 && (
        <>
          <p>총 {data.rows.length}건 · 미리보기 최대 100건</p>
          <Table cols={data.columns} rows={data.rows.slice(0, 100)} />
        </>
      )}
      {data && tab === 7 && (
        <>
          <h3>수신률 · 낮은 순</h3>
          <form
            onSubmit={(e) => {
              e.preventDefault()
              const f = new FormData(e.currentTarget)
              run(async () => {
                await api('limits', 'PUT', {
                  warning: Number(f.get('warning')) / 100,
                  normal: Number(f.get('normal')) / 100,
                })
                await load()
                M('수신률 기준 저장 완료')
              })
            }}
          >
            <div className="fields">
              {input('주의 기준 (%)', 'warning', 'number', String(data.limits.warning * 100))}
              {input('정상 기준 (%)', 'normal', 'number', String(data.limits.normal * 100))}
            </div>
            <button disabled={busy}>기준 저장</button>
          </form>
          <Table
            cols={['시작', '대상', '제외 시간 (초)', '적시 수신률', '최종 수신률', '상태', '추정 원인']}
            rows={data.rates.map((r: Item) => [
              when(r.bucket),
              r.name,
              Math.round(r.excluded_s),
              r.timely_rate == null ? '—' : (100 * r.timely_rate).toFixed(2) + '%',
              r.final_rate == null ? '—' : (100 * r.final_rate).toFixed(2) + '%',
              r.status,
              r.likely_cause,
            ])}
          />
          <h3>수집 중단</h3>
          <Table
            cols={['대상', '시작', '종료', '추정 원인']}
            rows={data.gaps.map((r: Item) => [r.target, when(r.start), when(r.end), r.likely_cause])}
          />
          <h3>이상 기록</h3>
          <Table
            cols={['센서', '구분', '시각', '보정']}
            rows={data.issues.map((r: Item) => [
              r.point_id,
              (
                {
                  missing: '누락',
                  range: '범위 밖',
                  jump: '급변',
                  stuck: '고정',
                  clock: '시각 오류',
                  comm_error: '통신 오류',
                  duplicate: '중복',
                  reverse: '역행',
                  out_of_order: '순서 오류',
                  unusual: '평소와 다름',
                  sum_mismatch: '합계 차이',
                } as Item
              )[r.kind] || r.kind,
              when(r.start_at),
              <button onClick={() => I(r.point_id + '|' + r.start_at)}>선택</button>,
            ])}
          />
          <form
            key={id}
            onSubmit={(e) => {
              e.preventDefault()
              const f = e.currentTarget
              run(() => save(f))
            }}
          >
            <b>원본 보존 보정</b>
            <div className="fields">
              {input('센서 ID', 'point', 'text', id.split('|')[0])}
              {input('측정 시각 (ISO 8601)', 'ts', 'text', id.split('|')[1])}
              {input('보정값', 'value', 'number')}
              {input('사유', 'reason')}
            </div>
            <button disabled={busy}>보정 저장</button>
          </form>
        </>
      )}
      {issued && <div className="sensorGuide" style={{background:'#edf8f3',padding:16}}>
        <b>센서 수신 키 · 지금만 표시됩니다</b>
        <p>POST {endpoint(issued.pid)}</p>
        <div>X-Sensor-Key　<code>{issued.token}</code></div>
        <p>키를 장비에 저장한 뒤 목록에서 관리 → 시험 전환을 실행하세요.</p>
        <button onClick={()=>issue(undefined)}>센서 키 확인 완료</button>
      </div>}
      {data && tab === 6 && (
        <>
          {editing&&sensor&&<Diagnostics channels={[{point_id:sensor.point_id,name:sensor.name}]} actor={manual?actor:undefined} adminKey={manual?key:undefined}/>}
          <Profiles api={api} refresh={()=>void run(load)}/>
          <Discovery api={api} disabled={busy||!!issued||editing} choose={item=>{
            selectCandidate(item)
            I('')
            H(undefined)
            M('')
            showLimits(false)
            F(item.point?'push':'mqtt')
            U('register')
            setEditing(true)
          }}/>
          <Bulk headers={manual?{'X-Actor':actor,'X-Admin-Key':key}:{'X-Sensor-Console':'1'}} refresh={()=>void run(load)}/>
          <div className="sensorGuide">현장 에이전트는 자동으로 시험을 시작합니다. 그 외에는 등록 후 관리 → 시험 전환을 실행하세요.
            기본 장비는 폴링 후 MQTT로 전송합니다. HTTP PUSH는 게이트웨이 또는 센서가 직접 전송합니다.</div>
          {limits && <Thresholds points={data.points} busy={busy} close={()=>{showLimits(false);M('')}} save={(pid,body)=>run(async()=>{
            await api('sensors/'+pid+'/thresholds','PUT',body)
            await load()
            M('알림 기준 저장 완료')
          })}/>}
          {editing && (
          <form key={id} className="sensorForm"
            onSubmit={(e) => {
              e.preventDefault()
              const f = e.currentTarget
              run(() => save(f))
            }}
          >
            <button type="button" style={{float:'right'}} onClick={() => {setEditing(false);H(undefined);M('')}}>닫기</button>
            <b>{sensor ? sensor.name + ' · ' + id : '신규 센서'}</b>
            {sensor && direct && <div className="sensorGuide">
              <div>POST {endpoint(id)}</div>
              <div>인증 헤더 X-Sensor-Key · 측정값 경로 {sensor.spec.value_path}</div>
              <button type="button" disabled={busy||!!issued} onClick={()=>{
                if(confirm('기존 키가 즉시 만료됩니다. 새 키를 발급할까요?'))void run(async()=>{
                  const result=await api(path+'/rotate-key','POST')
                  issue({pid:id,token:result.token})
                })
              }}>센서 키 재발급</button>
            </div>}
            {!sensor && (
              <div className="fields">
                {input('센서 ID', 'point', 'text', candidate?candidate.point:'mediaart.hall.env.temp_c')}
                {input('이름', 'name')}
                <label>
                  통신 방식
                  <select value={source} onChange={(e) => {F(e.target.value);U(e.target.value.startsWith('edge-')||['direct','push','mqtt'].includes(e.target.value)?'register':'probe');M('')}}>
                    {['modbus', 'bacnet', 'contact','push','edge-modbus','edge-rtu','edge-bacnet','edge-mqtt','direct','mqtt'].map((x) => (
                      <option key={x} value={x}>{x==='edge-modbus'?'현장 에이전트 · Modbus TCP':x==='edge-rtu'?'현장 에이전트 · Modbus RTU (RS-485)':x==='edge-bacnet'?'현장 에이전트 · BACnet/IP':x==='edge-mqtt'?'현장 에이전트 · MQTT 구독':x==='mqtt'?'외부 MQTT 구독':x==='direct'?'센서 직접 PUSH':x==='push'?'게이트웨이 HTTP PUSH':x}</option>
                    ))}
                  </select>
                </label>
                {mqtt && <label>MQTT 토픽<input name="topic" defaultValue={candidate?.topic} required maxLength={256} placeholder={data.mqtt.prefix+'house1/env'}/></label>}
                {direct || mqtt ? <label>JSON 측정값 경로<input name="value_path" required defaultValue={candidate?.path||"value"} maxLength={120}/></label> : push ? <GatewayChoice key={(candidate?.gateway||gateway?.gateway_id||'')+source} selected={candidate?.gateway||gateway?.gateway_id||''} gateways={data.gateways} driver={edge?source.slice(5):''}/>:input('주소', 'address', 'number', '10')}
                {edge&&<>
                  {source==='edge-mqtt'?input('정확한 토픽 (숫자 본문)','edgeTopic','text','larix/temp'):
                    source==='edge-rtu'?<label>레지스터 주소 (0부터)<input name="channel" type="number" min={0} max={65535} required defaultValue={0}/></label>:input(source==='edge-modbus'?'입력 레지스터 (0부터)':'Analog Value 번호','channel','number','0')}
                  {source==='edge-rtu'&&<label>읽기 방식<select name="function" defaultValue="4"><option value="4">FC04 · 입력 레지스터</option><option value="3">FC03 · 보유 레지스터</option></select></label>}
                  {['edge-modbus','edge-rtu'].includes(source)&&<RegisterFormat key={source}/>}
                  {['edge-modbus','edge-rtu'].includes(source)&&<label>장치 번호 (1~247)<input name="device" type="number" min={1} max={247} required defaultValue={1}/></label>}
                  {input('측정값 배율','multiplier','number','1')}
                  {source==='edge-rtu'?<p>v1.5 이상 · 현장 콘솔에서 RS-485 회선을 먼저 등록하세요. 같은 회선의 장비는 장치 번호로 구분합니다. 기본 UINT16 · AB 이외의 형식은 v1.6 이상이 필요합니다.</p>:source==='edge-modbus'?<p>FC04 · 기본 UINT16 · AB 이외의 형식은 v1.6 이상이 필요합니다.</p>:<p>통합 에이전트 v1.1 이상이 필요합니다. 등록하면 다음 상태 보고부터 시험 수집합니다. MQTT 주기는 예상 수신 간격입니다.</p>}
                </>}
                {input('단위', 'unit', 'text', candidate?'':'degC')}
                {input('주기 (초)', 'period', 'number', '60')}
                {!push && input('배율', 'scale', 'number', '0.1')}
              </div>
            )}
            {mqtt && <div className="sensorGuide">
              외부 MQTT · {data.mqtt.status} · 허용 접두어 {data.mqtt.prefix||'미설정'}
              {sensor && <div>{sensor.spec.topic} · {sensor.spec.value_path}</div>}
              {!sensor && <div>서버 설정 후 토픽 전체를 입력하세요. 시험 전환 시 자동으로 구독합니다.</div>}
            </div>}
            {!sensor && (direct||mqtt) && <div className="sensorGuide">
              {'예시 JSON {"data":{"temp":23.5}} → 경로 data.temp · 주기는 예상 전송 간격입니다.'}
            </div>}
            <div className="fields">
              <label>
                작업 선택
                <select value={action} onChange={(e) => U(e.target.value)}>
                  {options.map((x) => (
                    <option key={x} value={x}>
                      {labels[x]}
                    </option>
                  ))}
                </select>
              </label>
              {action === 'maintenance' &&
                input('점검 종료 (한국 시간)', 'until', 'datetime-local', kst(Date.now() + 3600000))}
              {action === 'restore' && (
                <label>
                  복원 버전
                  <select name="revision">
                    {history?.point_configs.map((r: Item) => (
                      <option key={r.revision} value={r.revision}>
                        {r.revision} · {r.reason}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              {action === 'operating' && (
                <>
                  {input('현장값', 'field', 'number')}
                  {input('화면값', 'screen', 'number')}
                  <label>
                    <input type="checkbox" required />
                    대조 확인
                  </label>
                </>
              )}
              {action === 'replace' && (
                <>
                  {input('새 기기 번호', 'serial')}
                  {sensor?.spec.unit === 'kWh' && (
                    <>
                      {input('기존 누적값', 'last', 'number')}
                      {input('새 누적값', 'first', 'number')}
                    </>
                  )}
                </>
              )}
              {['maintenance', 'operating', 'testing', 'restore', 'disabled'].includes(action) &&
                input('사유', 'reason')}
            </div>
            <button value="save" disabled={busy}>
              {labels[action]} 실행
            </button>
          </form>
          )}
          <p role="status">{busy ? '처리 중…' : message}</p>
          <p>
            gw-01 설정 ·{' '}
            {data.application === 'applied'
              ? '적용 완료'
              : data.application === 'failed'
                ? '적용 실패'
                : '적용 대기'}{' '}
            · 버전 {data.revision}
          </p>
          {!visible.length&&<p>해당 위치 또는 검색 조건에 맞는 센서가 없습니다.</p>}
          <Table
            cols={['센서', '상태', '수집 방식', '최근 값', '수신 시각', '주기', '알림 기준', '점검 종료', '설정']}
            rows={visible.map((r: Item) => [
              r.name,
              states[r.state],
              r.spec.edge?r.spec.gateway_id+' · '+r.spec.edge.driver+' · '+(r.spec.edge.link||'기본')+' · '+(r.spec.edge.ua_tag?.slice(0,10)||r.spec.edge.topic||r.spec.edge.channel)+(['rtu','modbus'].includes(r.spec.edge.driver)?' · '+describe(r.spec.edge):''):r.spec.gateway_id==='_mqtt'?'MQTT · '+r.spec.topic:r.spec.gateway_id==='_direct'?'센서 직접 PUSH':r.spec.source==='push'?r.spec.gateway_id+' · HTTP PUSH':'gw-01 · '+r.spec.source+' 폴링',
              r.value==null?'—':r.value+' '+r.spec.unit,
              when(r.received_at),
              r.spec.interval_s + '초',
              [r.thresholds?.config.lower && '하한 '+r.thresholds.config.lower.trip,
               r.thresholds?.config.upper && '상한 '+r.thresholds.config.upper.trip].filter(Boolean).join(' · ')||'—',
              when(r.maintenance_until),
              <button
                onClick={() =>
                  manage(r)
                }
              >
                관리 · {r.name}
              </button>,
            ])}
          />
          {history && (
            <Table
              cols={['변경 시각', '작업자', '내용']}
              rows={history.device_history.map((r: Item) => [when(r.happened_at), r.actor, r.kind])}
            />
          )}
        </>
      )}
      {(!data || tab !== 6) && <p role="status">{busy ? '처리 중…' : message}</p>}
      </div></div>
    </div>
  )
}

function GatewayChoice({selected,gateways,driver}:{selected:string,gateways:Item[],driver:string}){
  const [gid,choose]=useState(selected)
  const available=gateways.filter(g=>g.enabled&&g.protocol!=='MQTT')
  const gw=available.find(g=>g.gateway_id===gid)
  const links=Object.entries(gw?.links||{}).filter(([,proto])=>proto===driver)
  return <>
    <label>게이트웨이<select name="gateway" value={gid} onChange={e=>choose(e.target.value)} required>
      <option value="">장비 선택</option>
      {available.map(g=><option key={g.gateway_id} value={g.gateway_id}>{g.name} · {g.gateway_id}</option>)}
    </select></label>
    {['modbus','bacnet','rtu'].includes(driver)&&<label>{driver==='rtu'?'RS-485 회선':'현장 장비'}<select key={gid} name="edgeLink" defaultValue="" disabled={!gw} required={driver==='rtu'}>
      <option value="">{driver==='rtu'?'회선 선택':'기본 장비'}</option>
      {links.map(([id])=><option key={id} value={id}>{id}</option>)}
    </select><small>{!gw?'게이트웨이를 먼저 선택하세요.':links.length?'추가 장비 '+links.length+'대 · 최근 보고 기준':'추가 장비는 현장 콘솔 → 통신 설정에서 등록하세요.'}</small></label>}
  </>
}

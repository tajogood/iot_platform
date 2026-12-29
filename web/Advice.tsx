import * as React from 'react'
import { useState, useEffect } from 'react'

type Period = {
  start: string
  end: string
  minutes: number
  kwh: string
  coverage: number
  corrected: boolean
}
type Result = {
  day: string
  closed: boolean
  minimum: number
  threshold: number
  off_minutes: number
  usable_minutes: number
  advice: null | {
    periods: Period[]
    minutes: number
    kwh: string
    baseline: string
    potential: string
    price?: number
    estimated_won?: number
    source: string
    sentence: string
    version: string
    decision?: string
    note?: string
    actor?: string
  }
}
const outcomes: Record<string, string> = { applied: '반영', deferred: '보류', dismissed: '미반영' }
const messages: Record<string, string> = {
  disabled: 'AI 연결이 꺼져 있습니다.',
  budget: '월 호출 예산이 부족합니다.',
  unavailable: 'AI 서비스 응답을 받지 못했습니다.',
  rejected: 'AI 응답이 근거 수치 또는 문장 형식과 맞지 않습니다.',
  ai: '검증한 AI 문장을 적용했습니다.',
  cached: '이전에 검증한 문장입니다.',
}
const dateAt = (days: number) => new Date(Date.now() + (9 + days * 24) * 3600000).toISOString().slice(0, 10)
const number = (s: string) => Number(s).toLocaleString('ko-KR', { maximumFractionDigits: 6 })

export function Advice() {
  const [day, setDay] = useState(dateAt(-1)),
    [price, setPrice] = useState('')
  const [result, show] = useState<Result>(),
    [message, say] = useState(''),
    [busy, wait] = useState(false)
  const item = result?.advice
  async function load(signal?: AbortSignal) {
    const params = new URLSearchParams({ day })
    if (price) params.set('price', price)
    const res = await fetch('/local/advices?' + params, { signal, cache: 'no-store' })
    if (!res.ok) throw Error('날짜와 단가를 확인하세요. 단가는 0원 초과 100만 원 이하입니다.')
    const data = await res.json()
    if (!signal?.aborted) show(data)
  }
  useEffect(() => {
    const controller = new AbortController()
    load(controller.signal).catch((e) => {
      if (!controller.signal.aborted) say(e.message)
    })
    return () => controller.abort()
  }, [])
  async function run(task: () => Promise<void>) {
    wait(true)
    say('')
    try {
      await task()
    } catch (e) {
      say((e as Error).message)
    } finally {
      wait(false)
    }
  }
  async function save(form: HTMLFormElement, action: string) {
    const fields = new FormData(form)
    const get = (k: string) => String(fields.get(k) || '').trim()
    if (!get('key') || !get('actor')) throw Error('작업자 ID와 개인 키를 입력하세요.')
    const res = await fetch('/api/v1/manage/advices/' + day + '/' + action, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Actor': get('actor'), 'X-Admin-Key': get('key') },
      body: JSON.stringify({
        version: item?.version,
        ...(action === 'review' ? { note: get('note'), decision: get('decision') } : {}),
      }),
    })
    if (res.status === 409) {
      show(undefined)
      throw Error('근거가 변경되었습니다. 다시 분석하세요.')
    }
    if (!res.ok) throw Error('권한과 입력값을 확인하세요. AI 요청은 관리자만 가능합니다.')
    const data = await res.json()
    await load()
    say(action === 'review' ? '검토 결과를 저장했습니다.' : messages[data.source])
  }
  return (
    <div className="console alerts advice">
      <div className="panel">
        <div className="top">
          <b>제1전시실 · 냉난방</b>
          <small>한국 시간 · 15분 단위</small>
        </div>
        <form
          onSubmit={(e) => {
            e.preventDefault()
            run(() => load())
          }}
        >
          <div className="fields">
            <label>
              분석 날짜
              <input
                type="date"
                required
                max={dateAt(0)}
                disabled={busy}
                value={day}
                onChange={(e) => {
                  setDay(e.target.value)
                  show(undefined)
                  say('')
                }}
              />
            </label>
            <label>
              전력 단가 (원/kWh) · 선택
              <input
                type="number"
                min="0.0001"
                max="1000000"
                step="0.0001"
                placeholder="입력 시에만 추정액 표시"
                value={price}
                disabled={busy}
                onChange={(e) => {
                  setPrice(e.target.value)
                  show(undefined)
                  say('')
                }}
              />
            </label>
            <button value="calculate" disabled={busy}>
              사용량 분석
            </button>
          </div>
        </form>
        {result && (
          <p>
            {result.closed ? '휴관일' : '운영일'} · 운영 외 {result.off_minutes}분 중 분석 가능{' '}
            {result.usable_minutes}분
          </p>
        )}
        {result && !item && (
          <p>
            {result.usable_minutes < result.minimum
              ? '분석 가능한 자료가 부족합니다.'
              : '조건에 맞는 연속 초과 구간이 없습니다.'}
          </p>
        )}
        {result && (
          <p>
            운영 시간 밖에서 평균 전력이 {result.threshold} kW를 {result.minimum}분 이상 연속 초과한 구간을
            확인합니다. 전력 수신률 80% 미만, 누적계 누락, 점검 구간은 제외합니다.
          </p>
        )}
      </div>
      {item && (
        <>
          <article>
            <div className="top">
              예약 시간 점검{' '}
              <strong className="ok">{item.source === 'ai' ? 'AI 검증 완료' : '기본 안내'}</strong>
            </div>
            <h2>{item.sentence}</h2>
            {item.estimated_won != null && (
              <b>
                추정 절감액 {item.estimated_won.toLocaleString('ko-KR')}원 · {item.price}원/kWh
              </b>
            )}
          </article>
          <div className="panel">
            <b>계산 근거 · {result.day}</b>
            <p>
              측정 사용량 {number(item.kwh)} kWh − 대기 기준 {number(item.baseline)} kWh = 절감 가능량{' '}
              {number(item.potential)} kWh
            </p>
            <div className="scroll">
              <table>
                <thead>
                  <tr>
                    <th>시간대</th>
                    <th>가동 시간</th>
                    <th>사용량</th>
                    <th>최저 수신률</th>
                    <th>자료</th>
                  </tr>
                </thead>
                <tbody>
                  {item.periods.map((r) => (
                    <tr key={r.start}>
                      <td>
                        {r.start.slice(11, 16)} ~ {r.end.slice(0, 10) === day ? r.end.slice(11, 16) : '24:00'}
                      </td>
                      <td>{r.minutes}분</td>
                      <td>{number(r.kwh)} kWh</td>
                      <td>{(100 * r.coverage).toFixed(1)}%</td>
                      <td>{r.corrected ? '보정' : '원본'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <small>
              대기 기준은 설정 전력에 가동 시간을 곱한 값입니다. 초과분을 모두 줄인 경우의 추정치이며 실제
              절감 실적과 다를 수 있습니다.
            </small>
          </div>
          <div className="panel">
            <b>담당자 검토</b>
            <p>
              {item.decision ? outcomes[item.decision] + ' · ' + item.actor + ' · ' + item.note : '검토 전'}
            </p>
            <form
              key={item.version}
              autoComplete="off"
              onSubmit={(e) => {
                e.preventDefault()
                const f = e.currentTarget
                run(() => save(f, 'review'))
              }}
            >
              <div className="fields">
                <label>
                  작업자 ID
                  <input required name="actor" pattern="[a-zA-Z0-9_.-]+" />
                </label>
                <label>
                  개인 키<input required type="password" name="key" />
                </label>
                <label>
                  반영 여부
                  <select name="decision" defaultValue={item.decision || 'deferred'}>
                    {Object.entries(outcomes).map(([k, v]) => (
                      <option key={k} value={k}>
                        {v}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <label>
                검토 메모
                <input required name="note" maxLength={400} defaultValue={item.note} />
              </label>
              <button value="review" disabled={busy}>
                검토 저장
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={(e) => {
                  const f = e.currentTarget.form!
                  run(() => save(f, 'sentence'))
                }}
              >
                AI 문장 요청
              </button>
            </form>
          </div>
        </>
      )}
      <div role="status">{busy ? '처리 중…' : message}</div>
    </div>
  )
}

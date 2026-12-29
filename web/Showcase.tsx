import * as React from 'react'
import { useState } from 'react'

const paths = [
  'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  'M13 2L4 14h7l-1 8 10-13h-8z',
  'M12 2S5 10 5 15a7 7 0 0014 0c0-5-7-13-7-13z M9 15q0 3 3 3',
  'M3 4h18v13H3z M8 21h8 M12 17v4 M10 8l5 3-5 3z',
  'M4 17h16l-2-4V9a6 6 0 00-12 0v4z M10 21h4',
  'M4 20C0 7 12 7 20 3c1 15-6 18-14 14 M3 21l11-11',
  'M9 9a4 4 0 000 6 M15 9a4 4 0 010 6 M5 5a10 10 0 000 14 M19 5a10 10 0 010 14 M12 11v2',
  'M3 13h4l3-9 4 16 3-9h4',
  'M5 3h10l4 4v14H5z M9 11h6 M9 15h6 M14 3v5h5',
  'M4 6h4m4 0h8M4 18h10m4 0h2M4 12h8m4 0h4 M8 4v4h4V4z M12 10v4h4v-4z M14 16v4h4v-4z',
  'M3 4h18v16H3z M10 8l6 4-6 4z',
]
export function Icon({ n }: { n: number }) {
  return (
    <svg
      width="19"
      height="19"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinejoin="round"
      strokeLinecap="round"
      viewBox="0 0 24 24"
      aria-hidden
    >
      <path d={paths[n]} />
    </svg>
  )
}
const rooms = ['제1전시실', '제2전시실', '미디어홀', '로비']
const days = ['평일', '주말', '휴관일']
const seasons = ['봄', '여름', '가을', '겨울']
const colors = ['#13b999', '#3b87df', '#8b75d6', '#eea54e']
const round = (n: number) => Math.round(n * 10) / 10
function model(season: number, day: number, h: number, scenario: number) {
  const open = day !== 2 && h >= 9 && h < 18
  const traffic = open ? [24, 41, 58, 39, 62, 76, 69, 48, 27][h - 9] * (day === 1 ? 1.58 : 1) : 0
  const load = [0.7, 1.4, 0.78, 1.21][season]
  const data = rooms.map((name, i) => {
    const people = Math.round(traffic * [0.28, 0.24, 0.36, 0.12][i])
    const cooling = open || (scenario === 2 && i === 0 && h >= 18 && h < 22)
    const hvac = cooling ? round((3.5 + people * 0.13) * load) : 0.2
    const kw = round(hvac + (open ? [5.6, 4.7, 8.6, 1.5][i] : 0.3))
    const co2 = 430 + people * 11 + (scenario === 3 && i === 2 && open && h >= 13 && h < 16 ? 520 : 0)
    const leak = scenario === 1 && i === 3 && h >= 14 && h < 17
    const after = !open && cooling
    const issue = leak ? '누수 감지' : after ? '운영 외 냉난방' : co2 > 1000 ? '환기 필요' : ''
    return {
      name,
      people,
      kw,
      co2,
      hvac,
      leak,
      issue,
      after,
      temp: round([21.4, 23.5, 22.1, 20.6][season] + people * 0.04 + i * 0.2),
    }
  })
  return {
    data,
    open,
    total: round(data.reduce((a, r) => a + r.kw, 0)),
    people: data.reduce((a, r) => a + r.people, 0),
  }
}

function Plan({ active, choose, issues }: { active: number; choose: (i: number) => void; issues: string[] }) {
  return (
    <svg className="floor" viewBox="0 0 560 315" aria-label="전시관 공간 선택">
      <defs>
        <pattern id="dots" width="16" height="16" patternUnits="userSpaceOnUse">
          <circle cx="2" cy="2" r=".8" fill="#b8d1e2" />
        </pattern>
        <linearGradient id="art" x2="1" y2="1">
          <stop stopColor="#4351b6" />
          <stop offset=".52" stopColor="#1689be" />
          <stop offset="1" stopColor="#51e6c4" />
        </linearGradient>
        <filter id="shadow" x="-40%" y="-50%" width="185%" height="225%">
          <feDropShadow dx="0" dy="10" stdDeviation="9" floodColor="#244770" floodOpacity=".19" />
        </filter>
      </defs>
      <rect width="560" height="315" fill="url(#dots)" />
      <path filter="url(#shadow)" fill="#b6cddd" d="M26 160L280 30 534 160V173L280 303 26 173Z" />
      {rooms.map((room, i) => {
        const color = issues[i] ? '#e57c39' : colors[i]
        return (
          <g
            key={room}
            transform={'translate(' + [280, 408, 152, 280][i] + ' ' + [95, 160, 160, 225][i] + ')'}
            role="button"
            tabIndex={0}
            aria-label={room + ' 선택'}
            aria-pressed={active === i}
            onClick={() => choose(i)}
            onKeyDown={(e) => {
              if (['Enter', ' '].includes(e.key)) {
                e.preventDefault()
                choose(i)
              }
            }}
          >
            <path
              d="M-124 0L0 -63 124 0 0 63Z"
              fill={active === i ? '#fff' : '#edf4fc'}
              stroke="#fff"
              strokeWidth="4"
            />
            <path
              d="M-124 0L0 -63 124 0 0 63Z"
              fill={color}
              fillOpacity={active === i ? 0.28 : 0.06}
              stroke={active === i ? color : '#acc5d9'}
              strokeWidth={active === i ? 3 : 1}
            />
            <g fill="none" stroke="#a1bbd3" opacity=".45">
              {[-2, -1, 0, 1, 2].map((n) => (
                <path
                  key={n}
                  d={`M${-62 + n * 20} ${-31 - n * 10}l124 63 M${62 + n * 20} ${-31 + n * 10}l-124 63`}
                />
              ))}
            </g>
            <path d="M-124 0v-26L0 -89V-63Z" fill="#c7d8e9" />
            <path d="M0-89L124-26V0L0-63Z" fill="#dfeaf6" />
            <path d="M-124-26L0-89 124-26" stroke="white" strokeWidth="4" fill="none" />
            <g transform="matrix(1 -.51 0 1 -105 -31)">
              <rect width="89" height="19" rx="2" fill="url(#art)" />
              {Array.from({ length: 7 }, (_, n) => (
                <path
                  key={n}
                  d={`M0 ${8 + n}Q25 ${-5 + n} 43 ${7 + n}T89 ${5 + n}`}
                  stroke="white"
                  strokeWidth=".7"
                  opacity=".6"
                  fill="none"
                />
              ))}
            </g>
            {[0, 1, 2].map((n) => (
              <path
                key={n}
                transform={`translate(${24 + n * 31} ${-70 + n * 16})`}
                d="M0 0l21 11v16L0 16z"
                fill={color}
                opacity={0.45 + 0.22 * n}
              />
            ))}
            <rect
              x="-55"
              y="-16"
              width="110"
              height="34"
              rx="8"
              fill={active === i ? '#122d47' : '#fff'}
              stroke={color}
            />
            <circle cx="-39" cy="1" r="4" fill={color} />
            <text
              x="7"
              y="6"
              fontSize="15"
              fontWeight="700"
              textAnchor="middle"
              fill={active === i ? 'white' : '#213c53'}
            >
              {room}
            </text>
          </g>
        )
      })}
    </svg>
  )
}

export function Showcase() {
  const [season, S] = useState(1),
    [day, D] = useState(1),
    [hour, H] = useState(14),
    [scenario, A] = useState(0),
    [active, R] = useState(0)
  const series = Array.from({ length: 24 }, (_, h) => model(season, day, h, scenario))
  const { total, data, people, open } = series[hour]
  const room = data[active]
  const alerts = data.filter((r) => r.issue)
  const usage = round(series.slice(0, hour).reduce((sum, r) => sum + r.total, 0))
  const options = (labels: string[], value: number, set: (v: number) => void) => (
    <div className="choices">
      {labels.map((label, i) => (
        <button key={label} aria-pressed={value === i} onClick={() => set(i)}>
          {label}
        </button>
      ))}
    </div>
  )
  return (
    <div className="showcase">
      <div className="filters">
        {options(seasons, season, S)}
        {options(days, day, D)}
        <label>
          시연 상황
          <select
            value={scenario}
            onChange={(e) => {
              const v = Number(e.target.value)
              A(v)
              H(v === 2 ? 20 : 14)
              R(v === 1 ? 3 : v === 3 ? 2 : 0)
            }}
          >
            <option value="0">일상 운영</option>
            <option value="1">로비 누수</option>
            <option value="2">야간 냉난방</option>
            <option value="3">미디어홀 환기</option>
          </select>
        </label>
      </div>
      {scenario > 0 && (
        <div className="scenarioInfo">
          {
            [
              '',
              '14~17시 로비에서 누수 신호가 발생합니다.',
              '18~22시 제1전시실 냉난방이 계속 가동됩니다.',
              '개관일 13~16시 미디어홀 이산화탄소 농도가 높아집니다.',
            ][scenario]
          }
        </div>
      )}
      <div className="meters">
        {[
          ['현재 전력', total.toFixed(1), 'kW'],
          ['누적 사용량', usage.toFixed(1), 'kWh'],
          ['현재 관람객', people, '명'],
          ['확인 필요', alerts.length, '건'],
        ].map(([title, num, unit], i) => (
          <div key={title}>
            <div>
              <Icon n={[1, 7, 3, 4][i]} />
              {title}
            </div>
            <b>{num}</b> {unit}
          </div>
        ))}
      </div>
      {alerts.map((r) => (
        <button className="notice" key={r.name} onClick={() => R(rooms.indexOf(r.name))}>
          {r.name} · {r.issue}　→
        </button>
      ))}
      <div className="split">
        <div className="panel">
          <div className="top">
            <b>공간별 현황</b>
            <small>공간을 선택하세요</small>
          </div>
          <Plan active={active} choose={R} issues={data.map((r) => r.issue)} />
        </div>
        <div className="panel room" style={{ borderTopColor: colors[active] }}>
          <div className="top">
            <b>{room.name}</b>
            <strong className={room.issue ? '' : 'fine'}>{room.issue || '정상'}</strong>
          </div>
          {['소비 전력', '냉난방', '온도', '이산화탄소', '관람객', '누수 접점'].map((name, i) => (
            <p key={name}>
              {name}
              <b>
                {
                  [
                    room.kw.toFixed(1) + ' kW',
                    room.hvac.toFixed(1) + ' kW',
                    room.temp.toFixed(1) + ' °C',
                    room.co2 + ' ppm',
                    room.people + ' 명',
                    room.leak ? '감지' : '정상',
                  ][i]
                }
              </b>
            </p>
          ))}
          <div className="hint">
            {room.leak
              ? '로비 누수 위치와 주변 전기 설비를 확인하세요.'
              : room.after
                ? '운영 종료 후 냉난방이 가동 중입니다. 예약 종료 시간을 확인하세요.'
                : room.issue
                  ? '환기 상태를 점검하세요.'
                  : '선택한 공간에 확인할 이상이 없습니다.'}
          </div>
        </div>
      </div>
      <div className="panel timeline">
        <div className="top">
          <b>시간대별 전력 · kW</b>
          <strong className="fine">
            {String(hour).padStart(2, '0')}:00 · {day === 2 ? '휴관' : open ? '운영 중' : '운영 외'}
          </strong>
        </div>
        <div className="bars">
          {series.map((r, h) => (
            <button
              key={h}
              onClick={() => H(h)}
              aria-label={h + '시 전력 ' + r.total + ' kW'}
              aria-pressed={h === hour}
              title={h + '시 · ' + r.total + ' kW'}
            >
              <div style={{ height: Math.max(4, (r.total / 65) * 100) + '%' }} />
              {h % 3 === 0 ? <small>{h}시</small> : null}
            </button>
          ))}
        </div>
        <input
          aria-label="시연 시각"
          type="range"
          min="0"
          max="23"
          value={hour}
          onChange={(e) => H(Number(e.target.value))}
        />
        <small>
          막대나 슬라이더로 시간을 변경하세요. 누적 사용량은 자정부터 선택 시각 직전까지의 시간별 전력을
          합산합니다.
        </small>
      </div>
    </div>
  )
}

import type {Place} from './Inventory'
import * as React from 'react'
import {useEffect,useState} from 'react'
import * as echarts from 'echarts/core'
import './monitor.css'

type Reading={ts:string,received_at:string,value:number|null,quality:string}
type Sensor=Reading & {zone_id:number|null,topic:string,point_id:string,name:string,health:string,unit:string,period:number,gateway_id:string,source:string}
type Failure={sender:string,code:number,channel:string,last_at:string,attempts:number}
type Broker={status:string,subscribed:string[],rejected:string[],errors:Record<string,string>,last_seen:Record<string,string>}
type Snapshot={nodes:Place[],mqtt:Broker,points:Sensor[],errors:Failure[],now:string,history:Reading[],selected:string|null}
const clock=(s:string)=>s?new Date(s).toLocaleString('ko-KR',{hour12:false}):'—'
const attention=(s:Sensor)=>['미수신','수신 지연','품질 확인'].includes(s.health)
const route=(s:Sensor)=>s.gateway_id==='_mqtt'?'MQTT · '+s.topic:s.gateway_id==='_direct'?'센서 직접 PUSH':s.gateway_id+' · '+(s.source==='push'?'HTTP PUSH':s.source)
const quality:Record<string,string>={good:'정상',stale:'오래된 값',comm_error:'통신 오류',out_of_range:'범위 초과'}
const channels:Record<string,string>={direct:'센서 직접 PUSH',gateway:'게이트웨이 PUSH',heartbeat:'상태 보고'}
const hints:Record<number,string>={
  401:'현재 발급된 키와 인증 헤더를 확인하세요.',
  403:'장비 수신 중지 여부, 센서 소속과 시험·운영 상태를 확인하세요.',
  409:'같은 메시지 ID의 본문 변경 또는 측정값과 품질 불일치를 확인하세요.',
  413:'JSON 크기를 64 KiB 이하로 줄이세요.',
  422:'JSON 경로, 값 형식, 측정 시각과 메시지 ID를 확인하세요.',
}

export function Trend({rows,unit}:{rows:Reading[],unit:string}){
  const ref=React.useRef<HTMLDivElement>(null)
  useEffect(()=>{
    const chart=echarts.init(ref.current!)
    chart.setOption({
      animation:false,grid:{left:60,right:24,top:26,bottom:32},
      xAxis:{type:'time'},yAxis:{type:'value',scale:true,name:unit},
      tooltip:{trigger:'axis',renderMode:'richText'},
      series:[{type:'line',connectNulls:false,color:'#087c72',areaStyle:{opacity:0.07},
        data:[...rows].reverse().map(r=>[Date.parse(r.ts),r.value])}]
    })
    const observer=new ResizeObserver(()=>chart.resize())
    observer.observe(ref.current!)
    return ()=>{observer.disconnect();chart.dispose()}
  },[rows,unit])
  return <div ref={ref} style={{height:210,width:'100%',overflow:'hidden'}} aria-label="최근 측정 추이"/>
}

export function Monitor(){
  const [data,set]=useState<Snapshot>()
  const [query,search]=useState('')
  const [mode,filter]=useState('all')
  const [id,select]=useState('')
  const [paused,pause]=useState(false)
  const [tick,refresh]=useState(0)
  const [error,fail]=useState('')
  const [manual,login]=useState(false)
  const [auth,authorize]=useState<Record<string,string>>({})
  const [failedOnly,focus]=useState(false)
  useEffect(()=>{
    let active=true,timer:number
    const controller=new AbortController()
    async function load(){
      try{
        const res=await fetch('/api/v1/manage/sensors/monitor'+(id?'?point_id='+encodeURIComponent(id):''),{
          headers:{'X-Sensor-Console':'1',...auth},cache:'no-store',
          signal:AbortSignal.any([controller.signal,AbortSignal.timeout(9000)])
        })
        if(!active)return
        if([401,403].includes(res.status)){
          login(true);set(undefined);fail('관리자 권한이 필요합니다.');return
        }
        if(!res.ok)throw Error()
        const result=await res.json()
        if(active){set(result);fail('');login(false)}
      }catch{if(active)fail('갱신 실패 · 표시된 자료의 기준 시각을 확인하세요.')}
      if(active&&!paused)timer=window.setTimeout(load,5000)
    }
    void load()
    return ()=>{active=false;controller.abort();clearTimeout(timer)}
  },[id,tick,auth,paused])
  const [scope,pick]=useState('all')
  const nodes=data?.nodes||[]
  const places=new Map(nodes.map(n=>[n.id,n]))
  const rows=(data?.points||[]).filter(s=>scope==='all'||(scope==='none'?s.zone_id==null:places.get(s.zone_id||0)?.ancestors.includes(Number(scope))))
  const current=rows.find(s=>s.point_id===id)
  const visible=rows.filter(s=>(mode==='all'||(mode==='check'?attention(s):mode==='mqtt'?s.gateway_id==='_mqtt':mode==='push'?s.source==='push'&&s.gateway_id!=='_mqtt':s.source!=='push'))
    &&[s.point_id,s.name,s.health,route(s)].join(' ').toLowerCase().includes(query.trim().toLowerCase()))
  const errors=(data?.errors||[]).filter(e=>
    (scope==='all'||rows.some(s=>e.sender===s.point_id||e.sender===s.gateway_id))&&
    (!failedOnly||!current||e.sender===current.point_id||e.sender===current.gateway_id))
  return <div className="monitor alerts">
    <div className="alert-tools">
      <small>{data?clock(data.now)+' 기준':'수신 상태 조회'} · {paused?'갱신 정지':'5초마다 갱신'}</small>
      <button onClick={()=>pause(!paused)}>{paused?'자동 갱신 시작':'자동 갱신 정지'}</button>
      <button onClick={()=>refresh(tick+1)}>새로고침</button>
    </div>
    {error&&<p role="alert">{error}</p>}
    {manual&&<form className="fields" onSubmit={e=>{e.preventDefault();const f=new FormData(e.currentTarget)
      authorize({'X-Actor':String(f.get('actor')),'X-Admin-Key':String(f.get('key'))})}}>
      <label>작업자 ID<input name="actor" required/></label><label>관리자 키<input type="password" name="key" required/></label>
      <button value="login">조회</button></form>}
    {data&&<>
      <label>사업장 범위<select value={scope} onChange={e=>{pick(e.target.value);select('');focus(false)}}>
        <option value="all">전체 고객사</option><option value="none">미배정</option>
        {nodes.map(n=><option key={n.id} value={n.id}>{n.path}</option>)}</select></label>
      <div className="summary">
        <div>등록 센서<b>{rows.length}개</b></div>
        <div>정상 수신<b>{rows.filter(s=>s.health==='정상').length}개</b></div>
        <div>확인 필요<b>{rows.filter(attention).length}개</b></div>
      </div>
      {(data.mqtt.status!=='미설정'||rows.some(r=>r.gateway_id==='_mqtt'))&&<div className="panel">
        <b>외부 MQTT · {data.mqtt.status} · 구독 {data.mqtt.subscribed.filter(t=>rows.some(s=>s.topic===t)).length}개</b>
        <div className="scroll"><table><thead><tr><th>토픽</th><th>구독 상태</th><th>최근 메시지</th><th>처리 결과</th></tr></thead>
          <tbody>{Array.from(new Set(rows.filter(s=>s.gateway_id==='_mqtt').map(s=>s.topic))).map(t=>
            <tr key={t}><td>{t}</td>
              <td>{data.mqtt.subscribed.includes(t)?'구독 중':data.mqtt.rejected.includes(t)?'구독 거절':'미구독'}</td>
              <td>{clock(data.mqtt.last_seen[t])}</td><td>{data.mqtt.errors[t]||(data.mqtt.last_seen[t]?'처리 완료':'—')}</td>
            </tr>)}</tbody></table></div>
      </div>}
      <div className="panel">
        <div className="fields">
          <label>센서 검색<input type="search" value={query} placeholder="이름, ID, 게이트웨이, 상태" onChange={e=>search(e.target.value)}/></label>
          <label>표시 범위<select value={mode} onChange={e=>filter(e.target.value)}>
            <option value="all">전체 센서</option><option value="check">확인 필요</option>
            <option value="mqtt">외부 MQTT</option><option value="push">HTTP PUSH</option><option value="poll">폴링</option></select></label>
        </div>
        <small>마지막 측정 후 주기의 3배(최소 15초)가 지나면 지연으로 표시합니다. 센서명을 누르면 상세 내역이 열립니다.</small>
        <div className="scroll"><table><thead><tr><th>센서</th><th>수신 상태</th><th>최근 원본값</th><th>수집 경로</th><th>측정 시각</th><th>서버 수신 시각</th></tr></thead>
          <tbody>{visible.map(s=><tr key={s.point_id} className={s.point_id===id?'picked':''}>
            <td><button aria-pressed={s.point_id===id} onClick={()=>select(id===s.point_id?'':s.point_id)}>{s.name}</button></td>
            <td><span className={attention(s)?'warning':s.health==='정상'?'healthy':'neutral'}>{s.health}</span></td>
            <td>{s.value==null?'—':s.value+' '+s.unit}</td><td>{route(s)}<br/><small>{places.get(s.zone_id||0)?.path||'미배정'}</small></td><td>{clock(s.ts)}</td><td>{clock(s.received_at)}</td>
          </tr>)}</tbody></table></div>
        {!visible.length&&<small>조건에 맞는 센서가 없습니다.</small>}
      </div>
      {current&&<div className="panel">
        <div className="top"><b>{current.name} · {current.point_id}</b><button onClick={()=>select('')}>닫기</button></div>
        <small>최근 60건 · 예상 주기 {current.period}초 · {route(current)}</small>
        {data.selected!==id?<p>조회 중…</p>:!data.history.length?<p>수신한 측정값이 없습니다.</p>:<>
          <Trend rows={data.history} unit={current.unit}/>
          <div className="scroll"><table><thead><tr><th>측정 시각</th><th>수신 시각</th><th>원본값</th><th>품질</th></tr></thead>
            <tbody>{data.history.map(r=><tr key={r.ts}><td>{clock(r.ts)}</td><td>{clock(r.received_at)}</td>
              <td>{r.value==null?'—':r.value+' '+current.unit}</td><td>{quality[r.quality]}</td></tr>)}</tbody></table></div>
        </>}
      </div>}
      <div className="panel">
        <div className="top"><b>HTTP PUSH 거절 이력</b>
          {current&&<button onClick={()=>focus(!failedOnly)}>{failedOnly?'전체 보기':'선택한 송신처만 보기'}</button>}</div>
        <small>등록된 송신처별 누적 건수입니다. 최근 거절 순으로 최대 100개 조합을 표시합니다.</small>
        {!errors.length?<p>표시할 거절 이력이 없습니다.</p>:<div className="scroll">
          <table><thead><tr><th>마지막 거절</th><th>송신처</th><th>경로</th><th>응답</th><th>누적</th><th>확인 사항</th></tr></thead>
          <tbody>{errors.map(e=><tr key={e.channel+e.sender+e.code}><td>{clock(e.last_at)}</td><td>{e.sender}</td>
            <td>{channels[e.channel]}</td><td>HTTP {e.code}</td><td>{e.attempts}건</td><td>{hints[e.code]}</td></tr>)}</tbody></table>
        </div>}
      </div>
    </>}
  </div>
}

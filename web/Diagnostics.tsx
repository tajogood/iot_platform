import * as React from 'react'
import {Trend} from './Monitor'
import './diagnostics.css'

type Reading={ts:string,received_at:string,value:number|null,quality:string}
type Channel={point_id:string,name:string}
type Snapshot={
  point: null | (Channel & {source:string,state:string,spec:Record<string,any>})
  now:string, simulated?:boolean, history:Reading[],
  errors:{sender:string,channel:string,code:number,attempts:number,last_at:string}[],
  broker_error?:string,
  events:{point_id:string,actor:string,kind:string,happened_at:string}[],
  alerts:{target:string,title:string,opened_at:string,recovered_at:string|null}[]
}
const clock=(s:string)=>new Date(s).toLocaleString('ko-KR',{hour12:false})
const quality=(r:Reading)=>({good:'정상',comm_error:'통신 오류',stale:'오래된 값',out_of_range:'범위 초과'} as Record<string,string>)[r.quality]||r.quality
const pages=['측정 추이','수신 기록','장애 이력','설정 변경']
type Props={gid?:string,channels:Channel[],actor?:string,adminKey?:string}
export function Diagnostics(props:Props){
  const [choice,select]=React.useState('')
  const pid=props.channels.find(c=>c.point_id===choice)?.point_id||props.channels[0]?.point_id
  return <div className="diag">
    <div className="diagHead"><b>장비 진단</b>
    {props.gid&&props.channels.length>0&&<label>측정 채널
      <select value={pid} onChange={e=>select(e.target.value)}>
        {props.channels.map(c=><option key={c.point_id} value={c.point_id}>{c.name} · {c.point_id}</option>)}
      </select></label>}
    </div>
    <Detail key={pid||'empty'} {...props} pid={pid}/>
  </div>
}
function Detail({pid,gid,actor,adminKey}:Props & {pid?:string}){
  const [data,set]=React.useState<Snapshot>()
  const [page,tab]=React.useState(0)
  const [error,fail]=React.useState('')
  const [result,report]=React.useState('')
  const [testing,test]=React.useState(false)
  const [tick,reload]=React.useState(0)
  const [paused,pause]=React.useState(false)
  const request=React.useCallback(async(path:string,signal:AbortSignal,body?:unknown)=>{
    const headers:Record<string,string>={'Content-Type':'application/json','X-Sensor-Console':'1'}
    if(adminKey){headers['X-Admin-Key']=adminKey;headers['X-Actor']=actor||''}
    const r=await fetch('/api/v1/manage/'+path,{method:body?'POST':'GET',headers,cache:'no-store',
      signal:AbortSignal.any([signal,AbortSignal.timeout(10000)]),body:body?JSON.stringify(body):undefined})
    if(!r.ok){
      const detail=(await r.json().catch(()=>({}))).detail
      throw Error(typeof detail==='string'?detail:'진단 요청 실패 · '+r.status)
    }
    return r.json()
  },[actor,adminKey])
  const query=new URLSearchParams()
  if(pid)query.set('point_id',pid)
  if(gid)query.set('gateway_id',gid)
  const path='sensors/diagnostics?'+query.toString()
  const wait=React.useRef(0)
  const probe=React.useRef<AbortController|null>(null)
  React.useEffect(()=>()=>probe.current?.abort(),[])
  React.useEffect(()=>{
    const controller=new AbortController()
    let timer:number
    async function read(){
      try{
        const next:Snapshot=await request(path,controller.signal)
        if(controller.signal.aborted)return
        set(next);fail('')
        if(wait.current){
          const fresh=next.history.find(r=>Date.parse(r.received_at)>wait.current)
          if(fresh){
            wait.current=0;test(false)
            report('신규 수신 · '+clock(fresh.received_at)+' · '+quality(fresh))
          }
        }
      }catch(e){
        if(!controller.signal.aborted){set(undefined);fail((e as Error).message)}
      }
      if(!controller.signal.aborted&&!paused)timer=window.setTimeout(read,5000)
    }
    void read()
    return ()=>{controller.abort();clearTimeout(timer)}
  },[request,path,tick,paused])
  React.useEffect(()=>{
    if(!testing)return
    const timer=setTimeout(()=>{
      if(wait.current){wait.current=0;test(false);report('30초 동안 새 수신을 확인하지 못했습니다. 송신 주기와 장비 상태를 확인하세요.')}
    },30000)
    return ()=>clearTimeout(timer)
  },[testing])
  async function run(){
    if(!data?.point||testing)return
    test(true);report('시험 중…')
    const controller=probe.current=new AbortController()
    try{
      if(data.point.source==='push'){
        const start:Snapshot=await request(path,controller.signal)
        if(controller.signal.aborted)return
        wait.current=Date.parse(start.now)
        report('새 데이터 대기 중 · 최대 30초')
        pause(false);reload(t=>t+1)
      }else{
        const answer=await request('probe',controller.signal,data.point.spec)
        const r=answer.reading
        report(answer.ok&&r?.value!=null&&r.quality==='good'?'시험 읽기 성공 · '+r.value+' '+data.point.spec.unit:'시험 읽기 실패 · 통신 상태를 확인하세요.')
      }
    }catch(e){report((e as Error).message)}
    finally{if(!wait.current)test(false)}
  }
  if(!data)return <p>{error||'진단 정보 조회 중…'} {error&&<button onClick={()=>reload(t=>t+1)}>다시 조회</button>}</p>
  const {point,history,events,errors,alerts}=data
  const unit=point?.spec.unit||''
  const values=history.flatMap(r=>r.value!=null&&r.quality==='good'?[r.value]:[])
  const latest=history[0]
  const bad=history.filter(r=>r.quality!=='good')
  const push=point?.source==='push'
  return <>
    <div className="diagBar">
      <small>{data.simulated?'가상 장비 · ':''}{clock(data.now)} 기준 · {paused?'갱신 중지':'5초마다 갱신'}</small>
      <button disabled={testing} onClick={()=>pause(!paused)}>{paused?'갱신 재개':'일시 정지'}</button>
      {point&&<button className="diagTest" disabled={testing} onClick={run}>{data.simulated?'모의 ':''}{push?'신규 수신 테스트':'통신 시험 읽기'}</button>}
    </div>
    {result&&<p aria-live="polite">{data.simulated?'모의 결과 · ':''}{result}</p>}
    {point?<div className="diagStats">
      <div>최근 측정<b>{latest?.value==null?'—':latest.value+' '+unit}</b></div>
      <div>최저 / 최고<b>{values.length?Math.min(...values)+' / '+Math.max(...values):'—'}</b></div>
      <div>수신 품질<b>{latest?quality(latest):'미수신'}</b></div>
    </div>:<p>연결 센서가 없습니다. 게이트웨이 이력을 확인할 수 있습니다.</p>}
    <div className="diagTabs">{pages.map((title,i)=><button key={title} aria-pressed={page===i} onClick={()=>tab(i)}>{title}</button>)}</div>
    {page===0&&(history.length?<><Trend rows={history} unit={unit}/><small>최근 {history.length}건 · 마지막 수신 {clock(latest.received_at)} · 최저·최고는 정상값 기준</small></>:<p>측정 기록이 없습니다.</p>)}
    {page===1&&<div className="diagLog">
      {!history.length&&<p>수신 기록이 없습니다.</p>}
      {history.map(r=><div key={r.ts}><b>{r.value==null?'—':r.value+' '+unit} · {quality(r)}</b>수신 {clock(r.received_at)}<br/>측정 {clock(r.ts)}</div>)}
    </div>}
    {page===2&&<div className="diagLog">
      {!alerts.length&&!errors.length&&!bad.length&&!data.broker_error&&<p>조회 범위에 경보나 수신 오류가 없습니다.</p>}
      {data.broker_error&&<div>MQTT · {data.broker_error}</div>}
      {alerts.map((a,i)=><div key={i}><b>{a.title} · {a.target}</b>{clock(a.opened_at)} · {a.recovered_at?'복구 '+clock(a.recovered_at):'미복구'}</div>)}
      {errors.map((e,i)=><div key={i}><b>{e.sender} · {e.channel} · HTTP {e.code}</b>누적 거부 {e.attempts}건 · 마지막 {clock(e.last_at)}</div>)}
      {bad.map(r=><div key={r.ts}>{quality(r)} · {clock(r.ts)}</div>)}
    </div>}
    {page===3&&<div className="diagLog">
      {!events.length&&<p>저장된 설정 변경 이력이 없습니다.</p>}
      {events.map((e,i)=><div key={i}><b>{e.kind} · {e.point_id}</b>{clock(e.happened_at)} · {e.actor}</div>)}
    </div>}
  </>
}

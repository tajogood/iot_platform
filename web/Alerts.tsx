import {Policies,Timeline,priority,levels} from './AlarmTools'
import * as React from 'react'
import {useEffect, useState} from 'react'

type Alert = {
  code:string,id:number, title:string, target:string, stage:'open'|'acknowledged'|'acted'|'closed',
  opened_at:string, recovered_at:string|null, detail:{terms?:{pid:string,op:string,value:number}[],mode?:string,values?:Record<string,number|null>,level?:string,repeat?:number,name?:string, value?:number, unit?:string, threshold?:number, release?:number, required_s?:number, end_reason?:string}
}
type Feed = {items:Alert[], collecting:string[]}
type Rule = {code:string, title:string, trip:number, release:number, hold_s:number}
const stages = {open:'발생', acknowledged:'담당자 확인', acted:'조치 기록', closed:'종료'}
const steps = {open:'acknowledged',acknowledged:'acted',acted:'closed',closed:null} as const
const format = (ts:string)=>new Date(ts).toLocaleString('ko-KR',{timeZone:'Asia/Seoul',hour12:false})
const editable=['hvac','power','co2','heat','exhibit','silent','gateway']

export function Alerts({initialSettings=false,trial=false}:{initialSettings?:boolean,trial?:boolean}){
  const [query,search]=useState('')
  const [level,rank]=useState('')
  const [phase,filter]=useState('')
  const [expanded,expand]=useState<number>()
  const [policies,configure]=useState(false)
  const [feed,setFeed]=useState<Feed>()
  const [failed,setFailed]=useState(false)
  const [selected,setSelected]=useState<Alert>()
  const [page,setPage]=useState(0)
  const [history,setHistory]=useState(false)
  const [settings,setSettings]=useState(initialSettings)
  const [rules,setRules]=useState<Rule[]>([])
  const [code,setCode]=useState('hvac')
  const [message,setMessage]=useState('')
  const [pending,setPending]=useState(false)
  const [version,refresh]=useState(0)
  useEffect(()=>{
    let live=true
    async function poll(){
      try{
        const res=await fetch((trial?'/api/v1/manage/alerts':'/local/alerts')+'?limit=500&include_closed='+history,{headers:{'X-Sensor-Console':'1'},cache:'no-store',signal:AbortSignal.timeout(4000)})
        if(!res.ok)throw Error()
        const data=await res.json()
        if(live){setFeed(data);setFailed(false)}
      }catch{if(live)setFailed(true)}
      if(live)setTimeout(()=>{if(live)void poll()},trial?5000:1500)
    }
    void poll()
    return ()=>{live=false}
  },[history,version,trial])
  useEffect(()=>{
    if(settings)fetch('/local/rules').then(r=>r.json()).then(setRules).catch(()=>setMessage('규칙 조회 실패'))
  },[settings,version])

  async function submit(e:React.FormEvent<HTMLFormElement>){
    e.preventDefault()
    const form=e.currentTarget
    const data=new FormData(form)
    const value=(k:string)=>String(data.get(k)??'')
    const mode=(e.nativeEvent as SubmitEvent).submitter?.getAttribute('value')
    const path=mode==='action'?'alerts/'+selected?.id+'/actions':
      mode==='calendar'?'calendar/'+value('day'):'rules/'+code
    const body=mode==='action'?{stage:selected&&steps[selected.stage],note:value('note')}:
      mode==='calendar'?{kind:value('kind'),opens:value('opens'),closes:value('closes'),note:value('reason')}:
      {trip:Number(value('trip')),release:Number(value('release')),hold_s:Number(value('duration'))}
    if(mode==='calendar'&&!value('day')){setMessage('날짜를 선택하세요.');return}
    setPending(true)
    try{
      const res=await fetch('/api/v1/manage/'+path,{method:mode==='action'?'POST':'PUT',
        headers:trial?{'X-Sensor-Console':'1','Content-Type':'application/json'}:{'Content-Type':'application/json','X-Admin-Key':value('key'),'X-Actor':value('actor')},
        body:JSON.stringify(body)})
      const response=await res.json()
      if(!res.ok){setMessage(typeof response.detail==='string'?response.detail:'입력값을 확인하세요.');return}
      setMessage('저장했습니다.')
      setSelected(undefined)
      refresh(n=>n+1)
    }catch{setMessage('저장하지 못했습니다. 연결과 입력값을 확인하세요.')}
    finally{setPending(false)}
  }
  const all=feed?.items||[]
  const active=all.filter(a=>!a.recovered_at)
  const open=active.filter(a=>a.stage==='open')
  const items=all.filter(a=>(!level||priority(a)===level)&&(!phase||a.stage===phase)&&
    [a.title,a.target,a.detail.name].join(' ').toLowerCase().includes(query.trim().toLowerCase()))
    .sort((a,b)=>Number(!!a.recovered_at)-Number(!!b.recovered_at)||levels.indexOf(priority(a))-levels.indexOf(priority(b)))
  const repeat=open.filter(a=>{
    const interval=(a.detail.repeat??15)*60000
    return interval>0&&Date.now()-Date.parse(a.opened_at)>=interval
  })
  const pulse=repeat.map(a=>Math.floor((Date.now()-Date.parse(a.opened_at))/((a.detail.repeat??15)*60000)))
  const reset=()=>{setPage(0);expand(undefined)}
  const rule=rules.find(r=>r.code===code)
  const offset=Math.min(page*4,Math.max(0,Math.floor((items.length-1)/4)*4))
  return <div className="panel alerts">
    <div className="top"><b>운영 알림</b>
      <small>{failed?'연결 끊김':feed?'현재 발생 '+active.length+'건 · 검색 결과 '+items.length+'건 표시':'조회 중'}</small>
    </div>
    <div className="apStats">
      <div>긴급 · 미복구<b>{active.filter(a=>priority(a)==='긴급').length}</b></div>
      <div>미확인 · 미복구<b>{open.length}</b></div>
      <div>조치 대기<b>{all.filter(a=>a.stage==='acknowledged').length}</b></div>
      <div>종료 가능<b>{all.filter(a=>a.stage==='acted'&&a.recovered_at).length}</b></div>
    </div>
    {trial&&<small>체험판은 이 화면을 조회할 때 기준을 평가합니다. 외부 알림은 발송하지 않습니다.</small>}
    {!!repeat.length&&!failed&&<div className="apReminder" role="alert" key={pulse.join('-')}>미확인 경보 {repeat.length}건 · {repeat[0].title} · {pulse[0]}차 알림</div>}
    <div className="alert-tools">
      <button value="new" onClick={()=>configure(!policies)}>{policies?'복합 규칙 닫기':'+ 복합 규칙'}</button>
      <input aria-label="경보 검색" type="search" placeholder="센서명, ID, 경보 검색" value={query} onChange={e=>{search(e.target.value);reset()}}/>
      <select aria-label="등급 필터" value={level} onChange={e=>{rank(e.target.value);reset()}}><option value="">모든 등급</option>{levels.map(l=><option key={l}>{l}</option>)}</select>
      <select aria-label="처리 단계" value={phase} onChange={e=>{filter(e.target.value);reset();if(e.target.value==='closed')setHistory(true)}}><option value="">모든 단계</option>{Object.entries(stages).map(([k,v])=><option value={k} key={k}>{v}</option>)}</select>
      <button onClick={()=>{if(history&&phase==='closed')filter('');setHistory(!history);setPage(0)}}>{history?'미종료만 보기':'종료 포함'}</button>
      {!trial&&<button onClick={()=>{setSelected(undefined);setSettings(!settings);setMessage('')}}>{settings?'설정 닫기':'규칙 · 운영 달력'}</button>}
    </div>
    {policies&&<Policies refresh={()=>refresh(n=>n+1)}/>}
    {failed?<p>알림 목록을 갱신할 수 없습니다.</p>:feed&&!items.length?<p>확인할 알림이 없습니다.</p>:null}
    {items.slice(offset,offset+4).map(a=><React.Fragment key={a.id}><div data-alert={a.id} className="alert-row">
      <div><i className="apLevel" data-level={priority(a)}>{priority(a)}</i><small>{format(a.opened_at)} · {a.code==='compound'?'복합 조건':a.detail.name||a.target}</small>
        <b className={a.recovered_at?'':'alarm'}>{a.title}</b>
        {a.code==='compound'&&<div><small>{a.detail.terms?.map(t=>t.pid+' ('+(a.detail.values?.[t.pid]??'미수신')+') '+(t.op==='gt'?'> ':'< ')+t.value).join(a.detail.mode==='all'?' 그리고 ':' 또는 ')}</small></div>}
        {a.detail.release!=null&&<div><small>발생값 {a.detail.value} {a.detail.unit} · 기준 {a.detail.threshold} · 복귀 {a.detail.release} · 지속 조건 {a.detail.required_s}초</small></div>}
        <small>{stages[a.stage]}{a.recovered_at?(a.detail.end_reason?' · 규칙 변경으로 판정 종료 ':' · 정상 복귀 ')+format(a.recovered_at):''}</small></div>
      <button onClick={()=>expand(expanded===a.id?undefined:a.id)}>{expanded===a.id?'이력 닫기':'처리 이력'}</button>
      {steps[a.stage]&&<button disabled={a.stage==='acted'&&!a.recovered_at}
        onClick={()=>{setSettings(false);setSelected(a);setMessage('')}}>{stages[steps[a.stage]!]}</button>}
    </div>{expanded===a.id&&<Timeline id={a.id} stage={a.stage+String(a.recovered_at)}/>}</React.Fragment>)}
    {items.length>4&&<div className="alert-tools">
      <button disabled={!offset} onClick={()=>setPage(offset/4-1)}>이전</button>
      <small>{offset/4+1} / {Math.ceil(items.length/4)}</small>
      <button disabled={offset+4>=items.length} onClick={()=>setPage(offset/4+1)}>다음</button>
    </div>}
    {feed?.collecting.length?<small>전력 비교 · 자료를 모으는 중 (4주 필요)</small>:null}
    {(settings||selected)&&<form key={selected?.id??'settings'} autoComplete="off" onSubmit={submit}>
      {!trial&&<div className="fields"><label>작업자 ID<input required pattern="[a-zA-Z0-9_.-]+" name="actor"/></label>
        <label>관리자 키<input type="password" autoComplete="off" required name="key"/></label></div>}
      {selected&&<><b>#{selected.id} · {selected.title}</b>
        <label>기록할 내용<input required name="note" maxLength={500}/></label>
        <button value="action" disabled={pending}>기록 저장</button>
        <button type="button" onClick={()=>setSelected(undefined)}>취소</button></>}
      {settings&&rule&&<>
        <label>알림 규칙<select value={code} onChange={e=>setCode(e.target.value)}>
          {rules.filter(r=>editable.includes(r.code)).map(r=><option key={r.code} value={r.code}>{r.title}</option>)}
        </select></label>
        <small>단위 · {({hvac:'kW',power:'평소 대비 배수',co2:'ppm',heat:'°C',exhibit:'kW',silent:'수집 주기 배수',gateway:'초'} as Record<string,string>)[code]}</small>
        <div key={code+version} className="fields">{[['발생 기준','trip',rule.trip],['해제 기준','release',rule.release],['지속 시간(초)','duration',rule.hold_s]].map(([title,name,num])=>
          <label key={name}>{title}<input name={String(name)} required type="number" min="0" step={name==='duration'?1:'any'}
            defaultValue={num} readOnly={name==='duration'&&['silent','gateway'].includes(code)}/></label>)}</div>
        <button value="rule" disabled={pending}>규칙 저장</button>
        <div className="fields"><label>운영 날짜<input name="day" type="date"/></label>
          <label>구분<select name="kind"><option value="closed">휴관일</option><option value="event">행사일</option><option value="open">운영일</option></select></label>
          <label>개장<input name="opens" type="time" defaultValue="09:00"/></label>
          <label>폐장<input name="closes" type="time" defaultValue="18:00"/></label></div>
        <label>일정 메모<input name="reason" maxLength={200}/></label>
        <button value="calendar" disabled={pending}>일정 저장</button>
      </>}
    </form>}
    {message&&<p role="status">{message}</p>}
  </div>
}

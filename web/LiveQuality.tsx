import * as React from 'react'
import {useState,useEffect} from 'react'
import {inspect,defaults,type Point,type Limits} from './qualityChecks'
import './liveQuality.css'

const path='/api/v1/manage/sensors/live-quality'
const time=(t:string)=>new Date(t).toLocaleTimeString('ko-KR',{hour12:false,timeZone:'Asia/Seoul'})
async function request(id?:string,body?:object){
  const r=await fetch(path+(id?'/'+encodeURIComponent(id):''),{
    method:id?'PUT':'GET',headers:{'X-Sensor-Console':'1','Content-Type':'application/json'},
    body:JSON.stringify(body),cache:'no-store',signal:AbortSignal.timeout(9000)})
  if(!r.ok){
    const msg=await r.json().catch(()=>({}))
    throw Error(typeof msg.detail==='string'?msg.detail:'관리자 권한과 입력값을 확인하세요.')
  }
  return r.json()
}
function Editor({point,points,done}:{point:Point,points:Point[],done:(saved:boolean)=>void}){
  const [start]=useState(point)
  const [busy,lock]=useState(false),[error,fail]=useState('')
  const c=start.config??defaults(start)
  async function save(form:HTMLFormElement){
    const f=new FormData(form)
    const num=(key:string)=>f.get(key)?Number(f.get(key)):null
    const data:Limits={low:num('low'),high:num('high'),jump:num('jump'),flat:num('flat'),delta:num('delta'),peer:String(f.get('peer')||'')||null}
    if(data.low!=null&&data.high!=null&&data.low>=data.high)return fail('최솟값은 최댓값보다 작아야 합니다.')
    if(!!data.peer!==(data.delta!==null))return fail('비교 센서와 허용 편차를 함께 입력하세요.')
    if(data.jump===0||data.delta===0)return fail('변화량과 편차는 0보다 커야 합니다.')
    lock(true)
    try{await request(start.point_id,{...data,revision:start.revision,version:start.version});done(true)}
    catch(e){fail((e as Error).message)}
    finally{lock(false)}
  }
  const options=points.filter(p=>p.state==='operating'&&p.unit===start.unit&&p.point_id!==start.point_id)
  return <form className="lqEdit" onSubmit={e=>{e.preventDefault();void save(e.currentTarget)}}>
    <b>{start.name} · 실시간 점검 기준 ({start.unit})</b>
    <p>빈 항목은 검사하지 않습니다. 센서 설정 버전이 바뀌면 기본값을 사용합니다. 기존 경보와 집계 기준에는 영향을 주지 않습니다.</p>
    <div className="fields">
      {(['low','high','jump','flat'] as const).map((k,i)=><label key={k}>{['최솟값','최댓값','연속 측정 간 허용 변화량','고정 의심 횟수 (3~30)'][i]}
        <input type="number" name={k} defaultValue={c[k]??''} step={i===3?1:'any'} min={i===3?3:i===2?0:undefined} max={i===3?30:undefined}/></label>)}
      <label>비교 센서<select name="peer" defaultValue={c.peer||''}><option value="">비교 안 함</option>
        {options.map(p=><option key={p.point_id} value={p.point_id}>{p.name} · {p.gateway}</option>)}</select></label>
      <label>허용 편차<input type="number" name="delta" min="0" step="any" defaultValue={c.delta??''}/></label>
    </div>
    {error&&<p role="alert">{error}</p>}
    <button value="save" disabled={busy}>기준 저장</button> <button type="button" disabled={busy} onClick={()=>done(false)}>취소</button>
  </form>
}
export function LiveQuality({reports}:{reports?:React.ReactNode}){
  const [snapshot,set]=useState<{points:Point[],now:string}>()
  const [filter,select]=useState('전체'),[query,search]=useState(''),[editor,edit]=useState('')
  const [tick,refresh]=useState(0),[error,fail]=useState(''),[notice,notify]=useState('')
  const [history,toggle]=useState(false)
  useEffect(()=>{
    if(history)return
    let active=true,timer:number
    async function poll(){
      try{const data=await request();if(active){set(data);fail('')}}
      catch(e){if(active)fail('갱신 실패 · '+(e as Error).message)}
      if(active)timer=window.setTimeout(poll,10000)
    }
    void poll()
    return ()=>{active=false;clearTimeout(timer)}
  },[tick,history])
  const points=snapshot?.points??[],map=new Map(points.map(p=>[p.point_id,p]))
  const order=['점검','대기','정상','제외']
  const rows=points.map(p=>({p,...inspect(p,map,Date.parse(snapshot!.now))})).sort((a,b)=>order.indexOf(a.status)-order.indexOf(b.status))
  const visible=rows.filter(({p,status,issues})=>(filter==='전체'||status===filter)&&
    [p.name,p.point_id,p.gateway,...issues.map(i=>i.kind)].join(' ').toLowerCase().includes(query.trim().toLowerCase()))
  const selected=map.get(editor)
  return <div className="liveQ">
    {reports&&<div className="periods"><button aria-pressed={!history} onClick={()=>toggle(false)}>실시간 점검</button>
      <button aria-pressed={history} onClick={()=>toggle(true)}>기간별 수신률 · 이력</button></div>}
    {history?reports:<div className="panel alerts">
      <div className="top"><b>센서 품질 점검</b><small>{snapshot?time(snapshot.now)+' 기준 · 10초마다 갱신':'조회 중'}</small></div>
      <small>최근 원본 최대 30개를 확인합니다. 점검 결과는 측정값이나 제어 명령을 변경하지 않습니다.</small>
      <div className="lqStats">{['전체',...order].map(s=><button key={s} aria-pressed={s===filter} onClick={()=>select(s)}>{s}
        <b>{s==='전체'?rows.length:rows.filter(r=>r.status===s).length}</b></button>)}</div>
      <div className="alert-tools"><input aria-label="센서 검색" type="search" placeholder="센서, 게이트웨이, 점검 원인" value={query} onChange={e=>search(e.target.value)}/>
        <button onClick={()=>{refresh(t=>t+1);edit('');notify('')}}>새로고침</button>
        <small>결측 기준은 수집 주기 3배와 15초 중 긴 시간입니다.</small></div>
      {error&&<p role="alert">{error} {snapshot&&'· 이전 조회 결과입니다.'}</p>}
      <div role="status">{notice}</div>
      {selected&&<Editor key={editor} point={selected} points={points} done={saved=>{edit('');if(saved){refresh(t=>t+1);notify(selected.name+' 기준을 저장했습니다.')}}}/>}
      {snapshot&&!visible.length&&<p>해당하는 센서가 없습니다.</p>}
      {visible.map(({p,status,issues,info})=><div className="lqRow" key={p.point_id}>
        <div><b>{p.name}</b><small>{p.gateway} · {p.point_id}</small></div>
        <div><b>{p.samples[0]?.value??'—'} {p.unit}</b><small>{p.samples[0]?time(p.samples[0].ts):'측정값 없음'}</small></div>
        <div><span data-status={status}>{status}</span> {info}
          {issues.map(i=><div key={i.kind}><b>{i.kind}</b> · {i.reason}<small>{i.tip}</small></div>)}
          {p.state==='operating'&&p.unit!=='bool'&&<small>{p.config?'사용자 기준':'기본 기준'} · 수집 주기 {p.period}초</small>}
        </div>
        {p.state==='operating'&&p.unit!=='bool'&&<button aria-label={p.name+' 기준 설정'} onClick={()=>{edit(p.point_id);notify('');window.scrollTo(0,0)}}>기준 설정</button>}
      </div>)}
    </div>}
  </div>
}

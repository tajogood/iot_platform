import * as React from 'react'
import {useEffect,useRef,useState} from 'react'
import './board.css'

const types={temperature:'온도계',gauge:'게이지',chart:'추이 차트',alarms:'경보 목록',control:'장비 제어'}
type Kind=keyof typeof types
type Widget={kind:Kind,title:string,target:string,wide:boolean,low:number,high:number}
type Sample={ts:string,value:number|null,quality:string}
type Point={point_id:string,name:string,zone:string,unit:string,period:number,state:string,samples:Sample[]}
type Output={target:string,gateway:string,device:string,zone:string,ready:boolean,
  output:{name:string,kind:string,channel:string},last?:{status:string,actual:boolean|null,desired:boolean,created_at:string}}
type Facility={id:number,name:string,customer:string}
type Data={revision:number,widgets:Widget[],now:string,points:Point[],outputs:Output[],
  alarms:{id:number,title:string,target:string,opened_at:string,total:number}[]}
const time=(ts:string)=>new Date(ts).toLocaleTimeString('ko-KR',{timeZone:'Asia/Seoul',hour12:false})
const unit=(u:string)=>u==='degC'?'°C':u
const num=(v:number)=>v.toLocaleString('ko-KR',{maximumFractionDigits:3})
const statuses:Record<string,string>={queued:'전달 대기',sent:'응답 대기',success:'성공',failed:'실패',cancelled:'취소',expired:'시간 초과'}
const states:Record<string,string>={registered:'등록 대기',testing:'시험 중',operating:'운영',disabled:'사용 중지',maintenance:'점검'}
const api='/api/v1/manage/inventory/boards'

function Trend({samples,period}:{samples:Sample[],period:number}){
  const rows=[...samples].reverse()
  const values=rows.flatMap(s=>s.quality==='good'&&s.value!=null?[s.value]:[])
  if(!values.length)return <div className="bdEmpty">정상 측정값 대기</div>
  const min=Math.min(...values),max=Math.max(...values)
  const start=Date.parse(rows[0].ts),end=Date.parse(rows[rows.length-1].ts)
  let line='',prev=0
  const dots=rows.map((s,i)=>{
    if(s.quality!=='good'||s.value==null){prev=0;return null}
    const t=Date.parse(s.ts),x=end===start?160:6+308*(t-start)/(end-start)
    const y=min===max?50:90-80*(s.value-min)/(max-min)
    line+=(prev&&t-prev<=Math.max(15,period*3)*1000?'L':'M')+x+' '+y+' '
    prev=t
    return <circle key={i} cx={x} cy={y} r={rows.length>30?2:3.5} fill="#087e72">
      <title>{time(s.ts)} · {num(s.value)}</title></circle>
  })
  return <><svg viewBox="0 0 320 100" className="bdTrend" aria-label="측정값 추이">
    {[10,50,90].map(y=><path key={y} d={'M0 '+y+'h320'} stroke="#dce7ee" strokeDasharray="4 3"/>)}
    <path d={line} stroke="#087e72" strokeWidth="2.2" fill="none"/>{dots}
  </svg><div className="bdEnds">{time(rows[0].ts)}<b>최저 {num(min)} · 최고 {num(max)}</b>{time(rows[rows.length-1].ts)}</div></>
}

function Reading({point:p,w,now}:{point:Point,w:Widget,now:string}){
  const s=p.samples[0],v=s?.value
  const lag=s&&(Date.parse(now)-Date.parse(s.ts))/1000
  const issue=!s?'미수신':s.quality!=='good'?'품질 이상':lag>Math.max(15,3*p.period)?'수신 지연':lag< -5?'시각 확인':''
  const pct=v==null?0:Math.max(0,Math.min(100,(v-w.low)/(w.high-w.low)*100))
  const value=<div className="bdValue">{v==null?'—':num(v)} <small>{unit(p.unit)}</small></div>
  return <div className={'bdRead'+(issue?' warn':'')}>
    {w.kind==='chart'?<>{value}<Trend samples={p.samples} period={p.period}/></>:
    w.kind==='temperature'?<div className="bdThermo"><div className="bdTube"><div style={{height:pct+'%'}}/></div>
      <div>{value}<small>표시 범위 {w.low} ~ {w.high} °C</small></div></div>:
    <div className="bdDial"><svg viewBox="0 0 220 120">
      <path d="M15 108A95 95 0 0 1 205 108" pathLength="100" stroke="#e5eef2"/>
      {pct>0&&<path d="M15 108A95 95 0 0 1 205 108" pathLength="100" stroke={issue?'#bd681c':'#087e72'} strokeDasharray={pct+' 100'}/>}
    </svg>{value}<div className="bdEnds">{w.low}<div/>{w.high}</div></div>}
    <div className="bdMeta">{states[p.state]} · {issue||'정상'} {s&&' · '+time(s.ts)}</div>
  </div>
}

export function Board(){
  const [facilities,setFacilities]=useState<Facility[]>([]),[fid,pick]=useState(0)
  const [data,setData]=useState<Data>(),[draft,edit]=useState<{revision:number,widgets:Widget[]}>()
  const [kind,type]=useState<Kind>('temperature'),[err,fail]=useState(''),[network,offline]=useState('')
  const [busy,lock]=useState(false),[manual,ask]=useState(false),[notice,notify]=useState('')
  const [headers,auth]=useState<Record<string,string>>({'X-Sensor-Console':'1'})
  const [sending,control]=useState<{o:Output,on:boolean,id:string,revision:number}>()
  const seq=useRef(0),drag=useRef(-1)
  async function request(path:string,method='GET',body?:unknown){
    const res=await fetch(api+path,{method,headers:{...headers,'Content-Type':'application/json'},
      cache:'no-store',body:JSON.stringify(body),signal:AbortSignal.timeout(10000)})
    if(res.status===403||res.status===401){
      ask(true);setData(undefined);pick(0);edit(undefined);control(undefined);setFacilities([])
      throw Error('관리자 계정으로 로그인하세요.')
    }
    const result=await res.json()
    if(!res.ok)throw Error(typeof result.detail==='string'?result.detail:'위젯 설정을 확인하세요.')
    return result
  }
  async function refresh(){
    if(!fid)return
    const id=++seq.current
    try{
      const next:Data=await request('/'+fid)
      if(id===seq.current){setData(next);offline('')}
    }catch(e){if(id===seq.current)offline('갱신 실패 · '+(e as Error).message)}
  }
  useEffect(()=>{
    let live=true
    request('').then((items:Facility[])=>{
      if(live){ask(false);setFacilities(items);pick(items[0]?.id||0);fail('')}
    }).catch(e=>{if(live)fail(e.message)})
    return ()=>{live=false}
  },[headers])
  useEffect(()=>{
    if(!fid)return
    void refresh()
    const timer=setInterval(()=>{if(!document.hidden)void refresh()},5000)
    return ()=>{clearInterval(timer);seq.current++}
  },[fid,headers])
  const list=draft?.widgets||data?.widgets||[]
  const points=data?.points||[],outputs=data?.outputs||[]
  const replace=(widgets:Widget[])=>{if(draft)edit({...draft,widgets})}
  function move(i:number,j:number){
    if(!draft||i===j||i<0||j<0||j>=list.length)return
    const next=[...list]
    next.splice(j,0,...next.splice(i,1))
    replace(next)
  }
  function add(form:HTMLFormElement){
    const f=new FormData(form)
    const low=Number(f.get('low')||-10),high=Number(f.get('high')||50)
    if(low>=high)return fail('최댓값은 최솟값보다 커야 합니다.')
    replace([...list,{kind,target:String(f.get('target')||''),title:String(f.get('title')||'').trim(),
      low,high,wide:kind==='chart'||kind==='alarms'}])
    fail('');(form.elements.namedItem('title') as HTMLInputElement).value=''
  }
  async function save(){
    if(!draft)return
    lock(true);fail('');seq.current++
    try{
      const r=await request('/'+fid,'PUT',draft)
      setData(d=>d&&{...d,widgets:draft.widgets,revision:r.revision})
      edit(undefined);notify('관제 화면 저장 완료');await refresh()
    }catch(e){fail((e as Error).message)}finally{lock(false)}
  }
  async function send(form:HTMLFormElement){
    if(!sending)return
    const {o,on,id,revision}=sending
    const reason=String(new FormData(form).get('reason')).trim()
    if(!reason)return fail('제어 사유를 입력하세요.')
    lock(true);fail('');notify('')
    try{
      await request('/'+fid+'/command','POST',{gateway:o.gateway,revision,
        order:{...o.output,desired:on,command_id:id,reason}})
      control(undefined);notify('명령 접수 · 장비 응답을 확인하세요.');await refresh()
    }catch(e){fail((e as Error).message+' · 재전송 전 이력을 확인하세요.')}finally{lock(false)}
  }
  return <div className="alerts board">
    {manual?<form onSubmit={e=>{
      e.preventDefault();const f=new FormData(e.currentTarget)
      auth({'X-Actor':String(f.get('actor')),'X-Admin-Key':String(f.get('key'))})
    }}><label>작업자 ID<input name="actor" required/></label><label>관리자 키<input type="password" name="key" required/></label>
      <button value="login">조회</button></form>:
    <div className="bdToolbar">
      <label>관제 사업장<select disabled={busy||!!draft||!!sending} value={fid} onChange={e=>{
        seq.current++;setData(undefined);pick(+e.target.value);fail('');offline('');notify('')
      }}>{facilities.map(f=><option key={f.id} value={f.id}>{f.customer} / {f.name}</option>)}</select></label>
      <div className="bdStamp">{data&&<>{time(data.now)} 기준 · 한국 시간<br/>5초마다 갱신</>}</div>
      <button disabled={busy} onClick={()=>void refresh()}>지금 갱신</button>
      {draft?<><button disabled={busy} onClick={()=>{edit(undefined);fail('');void refresh()}}>편집 취소</button>
        <button value="save" disabled={busy||!!network||draft.revision!==data?.revision} onClick={()=>void save()}>배치 저장</button></>:
        <button value="edit" disabled={!data||busy||!!sending} onClick={()=>{
          if(data)edit({revision:data.revision,widgets:data.widgets});notify('');fail('')
        }}>관제 화면 편집</button>}
    </div>}
    {network&&<div role="alert">{network} · 마지막 조회 자료입니다.</div>}
    {err&&<div role="alert">{err}</div>}
    {notice&&<div role="status">{notice}</div>}
    {draft&&data&&draft.revision!==data.revision&&<div role="alert">다른 관리자가 변경했습니다. 편집을 취소해 최신 화면을 확인하세요.</div>}
    {!fid&&!manual&&<div className="bdEmpty">사업장 관리에서 고객사와 사업장을 등록하세요.</div>}
    {draft&&<form className="bdEditor" onSubmit={e=>{e.preventDefault();add(e.currentTarget)}}>
      <label>위젯 종류<select value={kind} onChange={e=>type(e.target.value as Kind)}>
        {Object.entries(types).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
      {kind!=='alarms'&&<label>연결 대상<select key={kind} name="target" required defaultValue="">
        <option value="">대상 선택</option>
        {kind==='control'?outputs.map(o=><option key={o.target} value={o.target}>{o.zone} / {o.device} / {o.output.name} · {o.output.channel}</option>):
          points.filter(p=>kind!=='temperature'||p.unit==='degC').map(p=><option key={p.point_id} value={p.point_id}>{p.zone} / {p.name} · {unit(p.unit)}</option>)}
      </select></label>}
      <label>표시 이름<input name="title" maxLength={60} placeholder="기본 이름 사용"/></label>
      {(kind==='temperature'||kind==='gauge')&&<React.Fragment key={kind}>
        <label>최솟값<input type="number" step="any" required name="low" defaultValue={kind==='temperature'?-10:0}/></label>
        <label>최댓값<input type="number" step="any" required name="high" defaultValue={kind==='temperature'?50:100}/></label>
      </React.Fragment>}
      <button type="submit" disabled={busy||list.length>=36}>위젯 추가</button>
      <small>카드를 끌거나 화살표로 이동하세요. {list.length} / 36개 · 편집 중에는 장비 제어가 잠깁니다.</small>
    </form>}
    {sending&&<form className="bdConfirm" onSubmit={e=>{e.preventDefault();void send(e.currentTarget)}}>
      <b>{sending.o.device} / {sending.o.output.name} · {sending.on?'켜기':'끄기'}</b>
      <div>수동 명령은 이 출력이 속한 자동제어 규칙 전체를 중지합니다.</div>
      <label>제어 사유<input name="reason" required maxLength={160} autoFocus/></label>
      <button value="send" disabled={busy||!!network}>명령 전송 확정</button>
      <button type="button" disabled={busy} onClick={()=>control(undefined)}>제어 취소</button>
    </form>}
    {data&&!list.length&&<div className="bdEmpty">관제 화면 편집에서 위젯을 추가하세요. 센서와 게이트웨이는 사업장 관리에서 구역에 배치할 수 있습니다.</div>}
    <div className="bdGrid">{data&&list.map((w,i)=>{
      const p=points.find(x=>x.point_id===w.target),o=outputs.find(x=>x.target===w.target)
      const last=o?.last
      return <div className={'bdCard'+(w.wide?' wide':'')} key={i} draggable={!!draft&&!busy}
        onDragStart={e=>{drag.current=i;e.dataTransfer.setData('text/plain',String(i))}}
        onDragEnd={()=>{drag.current=-1}} onDragOver={e=>{if(draft)e.preventDefault()}}
        onDrop={e=>{e.preventDefault();move(drag.current,i);drag.current=-1}}>
        {draft&&<div className="bdActions">
          <button aria-label="앞으로 이동" disabled={busy||!i} onClick={()=>move(i,i-1)}>←</button>
          <button aria-label="뒤로 이동" disabled={busy||i===list.length-1} onClick={()=>move(i,i+1)}>→</button>
          <button disabled={busy} onClick={()=>replace(list.map((x,j)=>i===j?{...x,wide:!x.wide}:x))}>{w.wide?'좁게':'넓게'}</button>
          <button disabled={busy} onClick={()=>replace(list.filter((_,j)=>j!==i))}>제거</button></div>}
        <div className="bdCaption">{types[w.kind]}{(p||o)&&'　/　'+(p?.zone||o?.zone)}</div>
        <h3>{w.title||p?.name||o?.output.name||(w.kind==='alarms'?'미복구 센서 경보':'연결 대상 없음')}</h3>
        {w.kind==='alarms'?<div className="bdAlerts"><b>{data.alarms[0]?.total||0}건</b>
          {!data.alarms.length&&<div>현재 미복구 센서 경보가 없습니다.</div>}
          {data.alarms.map(a=><div key={a.id}>{a.title}<br/><small>{points.find(x=>x.point_id===a.target)?.name} · {time(a.opened_at)}</small></div>)}
        </div>:o&&w.kind==='control'?<div className="bdControl">
          <div>{o.device} · {o.output.name} / {o.output.channel}</div>
          <div className="bdMeta">{o.ready?'제어 연결됨':'제어 연결 대기'} · {last?time(last.created_at)+' '+(last.desired?'켜기':'끄기')+' '+statuses[last.status]:'명령 없음'}</div>
          {[true,false].map(on=><button key={String(on)} disabled={!o.ready||busy||!!sending||!!draft||!!network||['queued','sent'].includes(last?.status||'')}
            onClick={()=>{control({o,on,id:crypto.randomUUID(),revision:data.revision});fail('');notify('');window.scrollTo(0,0)}}>{on?'켜기':'끄기'}</button>)}
        </div>:p?<Reading w={w} point={p} now={data.now}/>:<div className="bdEmpty">장비 배정 또는 출력 설정을 확인하세요.</div>}
      </div>
    })}</div>
  </div>
}

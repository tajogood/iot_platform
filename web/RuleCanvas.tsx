import * as React from 'react'
import {useRef,useState,useEffect} from 'react'
import type {AutomationData,Rule,Output,Prediction} from './Automation'
import './ruleCanvas.css'

type Pos={x:number,y:number}
type Input={point:string,low:string,high:string,highOn:boolean,value:string}
type Props={data:AutomationData&{ready:boolean,outputs:Output[]},existing:Rule|null,
  preview:(body:unknown)=>Promise<Prediction>,save:(body:unknown,version?:string)=>Promise<void>,
  close:(saved:boolean)=>void}
const days=['월','화','수','목','금','토','일']
const blank=():Input=>({point:'',low:'',high:'',highOn:true,value:''})
const targets=(r:Rule)=>[r.config.output,...r.config.additional||[]]
const clamp=(n:number,max:number)=>Math.round(Math.min(max,Math.max(14,n)))
const valid=(s:string,min:number,max:number)=>s!==''&&Number.isInteger(+s)&&+s>=min&&+s<=max

export function RuleCanvas({data,existing,preview,save,close}:Props){
  const dialog=useRef<HTMLDialogElement>(null)
  const frame=useRef<HTMLDivElement>(null)
  const drag=useRef<{id:string,x:number,y:number}|undefined>(undefined)
  const config=existing?.config,c=config?.condition
  const timetable=c?.mode==='schedule'?c:undefined
  const initial=c?.mode==='compound'?c.terms:c?.mode==='sensor'?[c]:[]
  const [inputs,setInputs]=useState<Input[]>(()=>initial.length?initial.map(t=>({
    point:t.point_id,low:String(t.low),high:String(t.high),highOn:t.on_high,value:''})):[blank()])
  const [channels,setChannels]=useState(existing?targets(existing).map(o=>o.channel):[''])
  const [schedule,setSchedule]=useState(!!timetable)
  const [week,setWeek]=useState(timetable?.days||days.map((_,i)=>i))
  const [start,setStart]=useState(timetable?.start||'09:00')
  const [end,setEnd]=useState(timetable?.end||'18:00')
  const [day,setDay]=useState(0),[minute,setMinute]=useState('12:00')
  const [operator,setOperator]=useState(c?.mode==='compound'?c.operator:'and')
  const [hold,setHold]=useState(String(config?.hold??0))
  const [interval,setIntervalValue]=useState(String(config?.interval??60))
  const [elapsed,setElapsed]=useState('0')
  const [missing,disconnect]=useState<string[]>([])
  const [from,link]=useState('')
  const [busy,lock]=useState(false)
  const [error,fail]=useState('')
  const [result,report]=useState('')
  const [dirty,mark]=useState(false)
  const fixed=!!existing?.enabled
  const blocked=busy||fixed
  const used=new Set(data.rules.filter(r=>r.version!==existing?.version).flatMap(r=>targets(r).map(o=>o.channel)))
  const available=data.outputs.filter(o=>!used.has(o.channel))
  const sources=(schedule?[inputs[0]]:inputs).map((_,i)=>'s'+i)
  const sinks=channels.map((_,i)=>'o'+i)
  const ids=[...sources,'logic','timer',...sinks]
  const edges=[...sources.map(s=>[s,'logic']),['logic','timer'],...sinks.map(o=>['timer',o])]
  const key=(a:string,b:string)=>a+'-'+b
  const [placed,place]=useState<Record<string,Pos>>(()=>Object.fromEntries((config?.layout||[]).map((p,i)=>[ids[i],p])))
  const defaultPos=(id:string):Pos=>{
    const middle=85+Math.floor((Math.max(sources.length,sinks.length)-1)*145)
    if(id==='logic'||id==='timer')return {x:id==='logic'?284:522,y:middle}
    return {x:id.startsWith('s')?24:760,y:24+Number(id.slice(1))*290}
  }
  const pos=(id:string)=>placed[id]||defaultPos(id)
  const width=Math.max(1008,...ids.map(id=>pos(id).x+246))
  const height=Math.max(366,...ids.map(id=>pos(id).y+286))
  useEffect(()=>{
    const d=dialog.current!
    d.showModal()
    return ()=>d.close()
  },[])
  function clear(){report('');fail('')}
  function change(){clear();mark(true)}
  function exit(){
    if(!busy&&(!dirty||fixed||confirm('저장하지 않은 변경 사항을 닫을까요?')))close(false)
  }
  function update(i:number,patch:Partial<Input>){
    setInputs(inputs.map((v,j)=>i===j?{...v,...patch}:v))
  }
  function port(id:string,side:'in'|'out',label:string){
    const outgoing=side==='out'
    const active=outgoing?from===id:edges.some(([a,b])=>a===from&&b===id)
    return <button type="button" className={'port '+side+(active?' hot':'')} disabled={blocked}
      aria-label={label+(outgoing?' 보내기 단자':' 받기 단자')} title={outgoing?'연결 시작':'연결 완료 또는 해제'}
      onClick={()=>{
        clear()
        if(outgoing){link(from===id?'':id);return}
        if(!edges.some(([a,b])=>a===from&&b===id))return fail('보내기 단자를 먼저 선택하고 다음 단계로 연결하세요.')
        const k=key(from,id)
        disconnect(missing.includes(k)?missing.filter(x=>x!==k):[...missing,k])
        link('');change()
      }}/>
  }
  function card(id:string,title:string,body:React.ReactNode){
    const p=pos(id)
    return <div key={id} className={'flowNode '+(id.startsWith('s')?'source':id.startsWith('o')?'sink':id)}
      style={{left:p.x,top:p.y}} data-node={id}>
      <div className="handle" onPointerDown={e=>{
        if(blocked||e.button!==0)return
        const rect=frame.current!.getBoundingClientRect()
        drag.current={id,x:e.clientX-rect.left-p.x,y:e.clientY-rect.top-p.y}
        e.currentTarget.setPointerCapture(e.pointerId)
      }} onPointerMove={e=>{
        const d=drag.current
        if(!d||d.id!==id||blocked)return
        const rect=frame.current!.getBoundingClientRect()
        const next={x:clamp(e.clientX-rect.left-d.x,1350),y:clamp(e.clientY-rect.top-d.y,2100)}
        place(old=>({...old,[id]:next}));mark(true)
      }} onLostPointerCapture={()=>{drag.current=undefined}}>
        <b>{title}</b>{!fixed&&' ⠿'}
      </div>
      {!id.startsWith('s')&&port(id,'in',title)}
      {!id.startsWith('o')&&port(id,'out',title)}
      <div className="nodeBody">{body}</div>
    </div>
  }
  function resize(sensor:boolean,add:boolean){
    const index=(sensor?inputs.length:channels.length)-(add?0:1)
    const edge=sensor?key('s'+index,'logic'):key('timer','o'+index)
    disconnect(add?[...missing,edge]:missing.filter(k=>k!==edge))
    if(sensor)setInputs(add?[...inputs,blank()]:inputs.slice(0,-1))
    else setChannels(add?[...channels,'']:channels.slice(0,-1))
    change();link('');place({})
    if(add)requestAnimationFrame(()=>frame.current?.querySelector('[data-node="'+(sensor?'s':'o')+index+'"]')?.scrollIntoView({block:'nearest',inline:'nearest'}))
  }
  async function submit(simulate:boolean){
    clear()
    if(missing.length)return fail('연결되지 않은 단자가 있습니다. 점선 양쪽의 단자를 차례로 누르세요.')
    if(!valid(interval,5,86400)||(!schedule&&!valid(hold,0,3600)))return fail('전환 간격은 5~86400초, 지속시간은 0~3600초입니다.')
    const out=channels.map(ch=>available.find(o=>o.channel===ch))
    if(out.some(o=>!o)||new Set(channels).size!==out.length)return fail('각 출력에 다른 장비를 선택하세요.')
    if(schedule&&(!week.length||!start||!end||start===end))return fail('시작 요일과 켜기·끄기 시각을 확인하세요.')
    if(!schedule){
      if(inputs.some(t=>!data.sensors.some(s=>s.point_id===t.point)||!t.low||!t.high||+t.low>=+t.high)
        ||new Set(inputs.map(t=>t.point)).size!==inputs.length)return fail('서로 다른 운영 센서를 선택하고 하한보다 큰 상한을 입력하세요.')
      if(simulate&&(inputs.some(t=>!t.value)||!valid(elapsed,0,86400)))return fail('각 센서의 시험값과 경과 시간을 입력하세요.')
    }
    const terms=inputs.map(t=>({mode:'sensor',point_id:t.point,low:+t.low,high:+t.high,on_high:t.highOn}))
    const condition=schedule?{mode:'schedule',days:week,start,end}:terms.length===1?terms[0]:{mode:'compound',operator,terms}
    const rule={condition,output:out[0],additional:out.slice(1),interval:+interval,hold:schedule?0:+hold,layout:ids.map(pos)}
    lock(true)
    try{
      if(simulate){
        const args=schedule?{weekday:day,minute}:{elapsed:+elapsed,values:Object.fromEntries(inputs.map(t=>[t.point,+t.value]))}
        const p=await preview({rule,...args})
        report('시험 결과 · '+p.channels.join(', ')+' · '+(p.target===null?'유지':(p.wait?p.wait+'초 더 지속 시 ':'')+(p.target?'켜기':'끄기')))
      }else if(!fixed){await save(rule,existing?.version);close(true)}
    }catch(e){fail((e as Error).message)}finally{lock(false)}
  }
  return <dialog ref={dialog} className="ruleCanvas" aria-label="자동제어 흐름" onCancel={e=>{e.preventDefault();exit()}}>
    <div className="flowBar"><b>자동제어 흐름</b>
      <small>{fixed?'활성 규칙 · 읽기 전용':'저장 후 별도 활성화'}</small>
      <button onClick={exit} disabled={busy}>편집기 닫기</button>
    </div>
    <div className="flowTools">
      <select aria-label="흐름 입력" disabled={blocked} value={schedule?'time':'sensor'} onChange={e=>{
        setSchedule(e.target.value==='time');link('');disconnect([]);place({});change()
      }}><option value="sensor">센서 조건</option><option value="time">요일 일정</option></select>
      {!schedule&&<><button disabled={blocked||inputs.length>=8} onClick={()=>resize(true,true)}>+ 센서</button>
      <button disabled={blocked||inputs.length===1} onClick={()=>resize(true,false)}>마지막 센서 제거</button></>}
      <button disabled={blocked||channels.length>=8} onClick={()=>resize(false,true)}>+ 출력</button>
      <button disabled={blocked||channels.length===1} onClick={()=>resize(false,false)}>마지막 출력 제거</button>
      <button disabled={blocked} onClick={()=>{place({});mark(true)}}>자동 정렬</button>
      <button disabled={blocked} onClick={()=>{link('');disconnect([]);change()}}>전체 연결</button>
    </div>
    <div className="flowHint">{fixed?'규칙을 중지하면 편집할 수 있습니다.':from?'다음 카드의 강조된 왼쪽 단자를 누르면 연결이 바뀝니다.':'제목을 끌어 이동하세요. 오른쪽 단자와 다음 카드의 왼쪽 단자를 누르면 연결하거나 해제합니다.'} · {missing.length?'미연결 '+missing.length+'개':'연결 완료'}</div>
    <div className="flowScroll"><div className="flowPlane" style={{width,height}} ref={frame}>
      <svg width={width} height={height} aria-hidden="true">{edges.map(([a,b])=>{
        const x=pos(a).x+210,y=pos(a).y+56,u=pos(b).x,v=pos(b).y+56
        const bend=Math.max(28,Math.abs(u-x)*.48)
        return <path key={key(a,b)} d={'M'+x+' '+y+' C'+(x+bend)+' '+y+','+(u-bend)+' '+v+','+u+' '+v}
          stroke={missing.includes(key(a,b))?'#b25829':'#168374'} strokeDasharray={missing.includes(key(a,b))?'5 5':undefined} fill="none" strokeWidth="2.5"/>
      })}</svg>
      <div onChange={change}>
      {schedule?card('s0','시작 요일',<div className="dayList">{days.map((d,i)=><label key={d}>
        <input disabled={blocked} type="checkbox" checked={week.includes(i)} onChange={()=>setWeek(week.includes(i)?week.filter(x=>x!==i):[...week,i])}/>{d}</label>)}</div>):
        inputs.map((t,i)=>card('s'+i,'센서 '+(i+1),<>
          <select disabled={blocked} aria-label={'센서 선택 '+(i+1)} value={t.point} onChange={e=>update(i,{point:e.target.value})}>
            <option value="">운영 센서 선택</option>
            {t.point&&!data.sensors.some(s=>s.point_id===t.point)&&<option value={t.point}>{t.point} · 확인 필요</option>}
            {data.sensors.map(s=><option key={s.point_id} value={s.point_id}>{s.name} · {s.unit}</option>)}
          </select>
          <div className="pair"><label>하한<input disabled={blocked} type="number" value={t.low} onChange={e=>update(i,{low:e.target.value})}/></label>
            <label>상한<input disabled={blocked} type="number" value={t.high} onChange={e=>update(i,{high:e.target.value})}/></label></div>
          <select disabled={blocked} aria-label={'방향 '+(i+1)} value={t.highOn?'high':'low'} onChange={e=>update(i,{highOn:e.target.value==='high'})}>
            <option value="high">상한 이상 켜기</option><option value="low">하한 이하 켜기</option></select>
          <label>시험값<input disabled={busy} type="number" value={t.value} onChange={e=>update(i,{value:e.target.value})}/></label>
        </>))}
      {card('logic',schedule?'시간대 · 한국 시간':'조건',schedule?<><label>켜기<input disabled={blocked} type="time" value={start} onChange={e=>setStart(e.target.value)}/></label>
        <label>끄기<input disabled={blocked} type="time" value={end} onChange={e=>setEnd(e.target.value)}/></label></>:
        <><select disabled={blocked||inputs.length===1} aria-label="조건 결합" value={operator} onChange={e=>setOperator(e.target.value as 'and'|'or')}>
          <option value="and">AND · 모두 충족</option><option value="or">OR · 하나 이상</option></select>
          <small>{operator==='and'?'하나라도 끄기 조건이면 끕니다.':'모두 끄기 조건일 때 끕니다.'}</small></>)}
      {card('timer','타이머',<>
        {!schedule&&<label>지속시간 (초)<input disabled={blocked} type="number" value={hold} onChange={e=>setHold(e.target.value)}/></label>}
        <label>최소 전환 간격 (초)<input disabled={blocked} type="number" value={interval} onChange={e=>setIntervalValue(e.target.value)}/></label>
      </>)}
      {channels.map((ch,i)=>card('o'+i,'출력 '+(i+1),<>
        <select disabled={blocked} aria-label={'출력 선택 '+(i+1)} value={ch} onChange={e=>setChannels(channels.map((x,j)=>j===i?e.target.value:x))}>
          <option value="">장비 선택</option>
          {ch&&!available.some(o=>o.channel===ch)&&<option value={ch}>{ch} · 확인 필요</option>}
          {available.map(o=><option key={o.channel} value={o.channel}>{o.name} · {o.channel}</option>)}
        </select><small>{ch||'연결할 출력 채널을 선택하세요.'}</small>
      </>))}
      </div>
    </div></div>
    <div className="flowBar" onChange={clear}>
      {schedule?<><select aria-label="시험 요일" value={day} disabled={busy} onChange={e=>setDay(+e.target.value)}>{days.map((d,i)=><option key={d} value={i}>{d}요일</option>)}</select>
        <input aria-label="시험 시각" type="time" value={minute} disabled={busy} onChange={e=>setMinute(e.target.value)}/></>:
        <label>시험 경과 (초)<input type="number" value={elapsed} disabled={busy} onChange={e=>setElapsed(e.target.value)}/></label>}
      <button disabled={busy} onClick={()=>submit(true)}>흐름 시험</button>
      {error?<div role="alert">{error}</div>:<div role="status">{result||'가상 입력만 평가합니다. 장비 명령은 전송하지 않습니다.'}</div>}
      {!fixed&&<button value="save" disabled={busy||!data.ready} onClick={()=>submit(false)}>흐름 저장</button>}
    </div>
  </dialog>
}

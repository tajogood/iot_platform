import { RuleCanvas } from './RuleCanvas'
import * as React from 'react'
import {useState} from 'react'

export type Output={channel:string,name:string,kind:string}
type Term={mode:'sensor',point_id:string,low:number,high:number,unit:string,on_high:boolean}
type Condition=Term|{mode:'schedule',start:string,end:string,days?:number[]}
  |{mode:'compound',operator:'and'|'or',terms:Term[]}
type Config={layout?:{x:number,y:number}[],output:Output,additional?:Output[],condition:Condition,interval:number,hold?:number}
export type Rule={channel:string,version:string,enabled:boolean,message:string,actor:string,config:Config}
export type AutomationData={rules:Rule[],sensors:{point_id:string,name:string,unit:string}[]}
export type Prediction={target:boolean|null,wait:number,channels:string[]}
const days=['월','화','수','목','금','토','일']
const outputs=(config:Config)=>[config.output,...config.additional||[]]
const names=(config:Config)=>outputs(config).map(o=>o.name+' · '+o.channel).join(', ')

function description(c:Condition):string{
  if(c.mode==='schedule')return (c.days?.map(i=>days[i]).join(' ')||'매일')+' '+c.start+' 켜기 · '+
    (c.end<c.start?'다음 날 ':'')+c.end+' 끄기 (한국 시간)'
  if(c.mode==='compound')return c.terms.map(description).join(' '+c.operator.toUpperCase()+' ')
  return c.point_id+' · '+c.high+' '+c.unit+' 이상 '+(c.on_high?'켜기':'끄기')+
    ' · '+c.low+' '+c.unit+' 이하 '+(c.on_high?'끄기':'켜기')
}

export function Automation({data,busy,change,preview,saveGraph}:{data:AutomationData&{ready:boolean,outputs:Output[]},
  saveGraph:(body:unknown,version?:string)=>Promise<void>,busy:boolean,change:(suffix:string,body:unknown)=>Promise<void>,preview:(body:unknown)=>Promise<Prediction>}){
  const [editor,edit]=useState<Rule|null>()
  const [notice,notify]=useState('')
  const [mode,setMode]=useState('sensor')
  const [count,setCount]=useState(1)
  const [primary,choose]=useState('')
  const [error,fail]=useState('')
  const [prediction,show]=useState('')
  const [testing,test]=useState(false)
  const available=data.outputs.filter(o=>!data.rules.some(r=>outputs(r.config).some(x=>x.channel===o.channel)))
  const rows=Array.from({length:count},(_,i)=>i)
  async function submit(form:HTMLFormElement,simulate:boolean){
    show('');fail('')
    const f=new FormData(form)
    const output=available.find(o=>o.channel===f.get('channel'))
    const additional=available.filter(o=>f.getAll('extra').includes(o.channel))
    if(!output||additional.length>7)return fail('출력을 1~8개 선택하세요.')
    const terms=rows.map(i=>({mode:'sensor',point_id:String(f.get('point'+i)),low:Number(f.get('low'+i)),
      high:Number(f.get('high'+i)),on_high:f.get('direction'+i)==='high'}))
    const condition=mode==='schedule'?{mode,start:f.get('start'),end:f.get('end'),days:f.getAll('day').map(Number)}:
      count===1?terms[0]:{mode:'compound',operator:f.get('operator'),terms}
    if(mode==='sensor'&&terms.some(t=>t.low>=t.high))return fail('하한은 상한보다 작아야 합니다.')
    if(mode==='schedule'&&(!f.has('day')||f.get('start')===f.get('end')))return fail('요일과 시작·종료 시각을 확인하세요.')
    const rule={output,additional,condition,hold:Number(f.get('hold')),interval:Number(f.get('interval'))}
    if(!simulate)return change('/rules',rule)
    if(mode==='sensor'&&rows.some(i=>!f.get('value'+i)))return fail('가상 측정값을 모두 입력하세요.')
    test(true)
    try{
      const inputs=mode==='sensor'?{values:Object.fromEntries(terms.map((t,i)=>[t.point_id,Number(f.get('value'+i))])),
        elapsed:Number(f.get('elapsed'))}:{weekday:Number(f.get('weekday')),minute:f.get('minute')}
      const p=await preview({rule,...inputs})
      show('예상 결과 · '+p.channels.join(', ')+' · '+(p.target===null?'유지':(p.wait?p.wait+'초 더 지속 시 ':'')+(p.target?'켜기':'끄기')))
    }catch(e){fail((e as Error).message)}finally{test(false)}
  }
  function act(r:Rule,action:string){
    if(action==='enable'&&!confirm(names(r.config)+' · '+description(r.config.condition)+
      '\n다음 조건 평가부터 실제 제어 명령이 발행됩니다. 활성화할까요?'))return
    if(action==='delete'&&!confirm('이 규칙을 삭제할까요?'))return
    void change('/rules/change',{action,version:r.version})
  }
  return <div className="autoRules">
    {editor!==undefined&&<RuleCanvas data={data} existing={editor} preview={preview}
      save={saveGraph} close={saved=>{edit(undefined);if(saved)notify('저장 완료 · 규칙을 활성화해야 작동합니다.')}}/>}
    <button value="new" disabled={busy||!available.length} onClick={()=>{notify('');edit(null)}}>시각적 규칙 만들기</button>
    {notice&&<div role="status">{notice}</div>}
    <h4>자동제어 규칙 · {data.rules.filter(r=>r.enabled).length}개 활성</h4>
    <div className="meta">수동 명령을 보내면 해당 그룹의 자동제어가 중지됩니다. 이미 전달한 명령과 장비 상태는 바뀌지 않습니다.</div>
    {data.rules.map(r=><div key={r.channel} className="autoRule">
      <div><b>{names(r.config)}</b>　{r.enabled?'활성':'비활성'}</div>
      <div>{description(r.config.condition)}</div>
      <div className="meta">지속 {r.config.hold||0}초 · 최소 간격 {r.config.interval}초 · {r.actor} · {r.message}</div>
      <button disabled={busy} onClick={()=>{notify('');edit(r)}}>{r.enabled?'흐름 보기':'흐름 편집'}</button>
      <button disabled={busy||(!r.enabled&&!data.ready)} onClick={()=>act(r,r.enabled?'pause':'enable')}>
        {r.enabled?'규칙 중지':'규칙 활성화'}</button>
      {!r.enabled&&<button disabled={busy} onClick={()=>act(r,'delete')}>규칙 삭제</button>}
    </div>)}
    {available.length>0&&<details>
      <summary>자동제어 규칙 추가</summary>
      <form key={available.map(o=>o.channel).sort().join(',')} onChange={()=>{show('');fail('')}}
        onSubmit={e=>{e.preventDefault();void submit(e.currentTarget,(e.nativeEvent as SubmitEvent).submitter?.getAttribute('value')==='preview')}}>
        <fieldset disabled={busy||testing}>
        <div className="fields">
          <label>제어 출력<select name="channel" required defaultValue="" onChange={e=>choose(e.target.value)}>
            <option value="">출력 선택</option>
            {available.map(o=><option key={o.channel} value={o.channel}>{o.name} · {o.channel}</option>)}
          </select></label>
          <label>작동 조건<select value={mode} onChange={e=>setMode(e.target.value)}>
            <option value="sensor">센서 상하한</option><option value="schedule">요일별 지정 시간</option>
          </select></label>
          <label>최소 전환 간격 (초)<input type="number" min={5} max={86400} name="interval" required defaultValue={60}/></label>
        </div>
        {primary&&available.length>1&&<div className="choices">함께 제어
          {available.filter(o=>o.channel!==primary).map(o=><label key={o.channel}><input type="checkbox" name="extra" value={o.channel}/>{o.name} · {o.channel}</label>)}
        </div>}
        {mode==='sensor'?<>
          {rows.map(i=><div key={i} className="fields term">
            <label>기준 센서{count>1?' '+(i+1):''}<select name={'point'+i} required defaultValue="">
              <option value="">운영 센서 선택</option>
              {data.sensors.map(s=><option key={s.point_id} value={s.point_id}>{s.name} · {s.unit}</option>)}
            </select></label>
            <label>하한<input name={'low'+i} type="number" step="any" required/></label>
            <label>상한<input name={'high'+i} type="number" step="any" required/></label>
            <label>제어 방향<select name={'direction'+i} required defaultValue="">
              <option value="">방향 선택</option><option value="high">상한 이상 켜기 · 하한 이하 끄기</option>
              <option value="low">하한 이하 켜기 · 상한 이상 끄기</option>
            </select></label>
          </div>)}
          <button type="button" disabled={count>=8} onClick={()=>{setCount(count+1);show('')}}>센서 조건 추가</button>
          {count>1&&<button type="button" onClick={()=>{setCount(count-1);show('')}}>마지막 조건 삭제</button>}
          <div className="fields">
            {count>1&&<label>켜기 조건<select name="operator"><option value="and">모두 충족 (AND)</option><option value="or">하나 이상 충족 (OR)</option></select></label>}
            <label>조건 지속시간 (초)<input name="hold" type="number" min={0} max={3600} defaultValue={0} required/></label>
          </div>
          <div className="meta">AND는 하나라도 끄기 조건이면 끄고, OR는 모두 끄기 조건일 때 끕니다. 측정 이상 시 전체 보류합니다.</div>
        </>:<>
          <div className="choices">시작 요일 {days.map((d,i)=><label key={d}><input type="checkbox" name="day" defaultChecked value={i}/>{d}</label>)}</div>
          <div className="fields">
            <label>켜는 시각<input name="start" type="time" required/></label>
            <label>끄는 시각<input name="end" type="time" required/></label>
          </div>
          <div className="meta">한국 시간 기준 · 자정을 넘기면 다음 날 종료합니다. 지정 시간 밖은 끄기입니다.</div>
        </>}
        <div className="simulation">
          <b>실행 미리보기</b>
          <div className="meta">가상 입력으로 조건만 계산합니다. 장비 상태와 최소 전환 간격은 제외하며 명령은 보내지 않습니다.</div>
          <div className="fields">
          {mode==='sensor'?<>
            {rows.map(i=><label key={i}>가상 측정값 {i+1}<input type="number" step="any" name={'value'+i}/></label>)}
            <label>경과 시간 (초)<input name="elapsed" type="number" min={0} max={86400} defaultValue={0}/></label>
          </>:<>
            <label>가상 요일<select name="weekday">{days.map((d,i)=><option key={d} value={i}>{d}</option>)}</select></label>
            <label>가상 시각<input name="minute" type="time" defaultValue="12:00"/></label>
          </>}
          </div>
          <button value="preview">조건 시험</button>
          {prediction&&<div role="status">{prediction}</div>}
        </div>
        {error&&<div role="alert">{error}</div>}
        <button value="save" disabled={!data.ready}>규칙 저장</button>
        </fieldset>
      </form>
    </details>}
  </div>
}

import * as React from 'react'
import {useState} from 'react'

type Output={channel:string,name:string,kind:string}
type Condition={mode:'sensor',point_id:string,low:number,high:number,unit:string,on_high:boolean}
  |{mode:'schedule',start:string,end:string}
type Rule={channel:string,version:string,enabled:boolean,message:string,actor:string,
  config:{output:Output,condition:Condition,interval:number}}
export type AutomationData={rules:Rule[],sensors:{point_id:string,name:string,unit:string}[]}

function description(c:Condition){
  if(c.mode==='schedule')return '매일 '+c.start+' 켜기 · '+c.end+' 끄기 (한국 시간)'
  return c.point_id+' · '+c.high+' '+c.unit+' 이상 '+(c.on_high?'켜기':'끄기')+
    ' · '+c.low+' '+c.unit+' 이하 '+(c.on_high?'끄기':'켜기')
}

export function Automation({data,busy,change}:{data:AutomationData&{ready:boolean,outputs:Output[]},
  busy:boolean,change:(suffix:string,body:unknown)=>Promise<void>}){
  const [mode,setMode]=useState('sensor')
  const [error,fail]=useState('')
  const available=data.outputs.filter(o=>!data.rules.some(r=>r.channel===o.channel))
  function save(form:HTMLFormElement){
    const f=new FormData(form)
    const output=available.find(o=>o.channel===f.get('channel'))
    if(!output)return fail('제어 출력을 선택하세요.')
    const condition=mode==='sensor'?{mode,point_id:f.get('point'),low:Number(f.get('low')),
      high:Number(f.get('high')),on_high:f.get('direction')==='high'}:
      {mode,start:f.get('start'),end:f.get('end')}
    if(mode==='sensor'&&Number(f.get('low'))>=Number(f.get('high')))return fail('하한은 상한보다 작아야 합니다.')
    if(mode==='schedule'&&condition.start===condition.end)return fail('시작과 종료 시각은 달라야 합니다.')
    fail('')
    void change('/rules',{output,condition,interval:Number(f.get('interval'))})
  }
  function act(r:Rule,action:string){
    if(action==='enable'&&!confirm(r.config.output.name+' · '+description(r.config.condition)+
      '\n다음 조건 평가부터 실제 제어 명령이 발행됩니다. 활성화할까요?'))return
    if(action==='delete'&&!confirm('이 규칙을 삭제할까요?'))return
    void change('/rules/change',{action,version:r.version})
  }
  return <div className="autoRules">
    <h4>자동제어 규칙 · {data.rules.filter(r=>r.enabled).length}개 활성</h4>
    <div className="meta">출력당 규칙 1개 · 수동 명령을 보내면 자동제어가 중지됩니다. 중지해도 이미 전달한 명령과 장비 상태는 바뀌지 않습니다.</div>
    {data.rules.map(r=><div key={r.channel} className="autoRule">
      <div><b>{r.config.output.name} · {r.channel}</b>　{r.enabled?'활성':'비활성'}</div>
      <div>{description(r.config.condition)}</div>
      <div className="meta">최소 간격 {r.config.interval}초 · {r.actor} · {r.message}</div>
      <button disabled={busy||(!r.enabled&&!data.ready)} onClick={()=>act(r,r.enabled?'pause':'enable')}>
        {r.enabled?'규칙 중지':'규칙 활성화'}</button>
      {!r.enabled&&<button disabled={busy} onClick={()=>act(r,'delete')}>규칙 삭제</button>}
    </div>)}
    {available.length>0&&<details>
      <summary>자동제어 규칙 추가</summary>
      <form onSubmit={e=>{e.preventDefault();save(e.currentTarget)}}>
        <div className="fields">
          <label>제어 출력<select name="channel" required defaultValue="">
            <option value="">출력 선택</option>
            {available.map(o=><option key={o.channel} value={o.channel}>{o.name} · {o.channel}</option>)}
          </select></label>
          <label>작동 조건<select value={mode} onChange={e=>{setMode(e.target.value);fail('')}}>
            <option value="sensor">센서 상하한</option><option value="schedule">매일 지정 시간</option>
          </select></label>
          {mode==='sensor'?<>
            <label>기준 센서<select name="point" required defaultValue="">
              <option value="">운영 센서 선택</option>
              {data.sensors.map(s=><option key={s.point_id} value={s.point_id}>{s.name} · {s.unit}</option>)}
            </select></label>
            <label>하한<input name="low" type="number" step="any" required/></label>
            <label>상한<input name="high" type="number" step="any" required/></label>
            <label>제어 방향<select name="direction" required defaultValue="">
              <option value="">방향 선택</option><option value="high">상한 이상 켜기 · 하한 이하 끄기</option>
              <option value="low">하한 이하 켜기 · 상한 이상 끄기</option>
            </select></label>
          </>:<>
            <label>켜는 시각<input name="start" type="time" required/></label>
            <label>끄는 시각<input name="end" type="time" required/></label>
          </>}
          <label>최소 전환 간격 (초)<input type="number" min={5} max={86400} name="interval" required defaultValue={60}/></label>
        </div>
        <div className="meta">{mode==='sensor'?'같은 게이트웨이의 운영 센서만 선택할 수 있습니다. 활성화 후 새 정상값부터 평가합니다.':'한국 시간 기준입니다. 설정 시간 밖에서는 끄기 명령을 보냅니다.'}</div>
        {error&&<div role="alert">{error}</div>}
        <button value="save" disabled={busy||!data.ready}>규칙 저장</button>
      </form>
    </details>}
  </div>
}

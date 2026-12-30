import * as React from 'react'
import {useState} from 'react'

type Limit={trip:number,release:number,hold_s:number}
type Config={upper:Limit|null,lower:Limit|null}
type Sensor={name:string,point_id:string,state:string,spec:{unit:string},value:number|null,
  thresholds?:{config:Config,revision:number}|null}

function Direction({name,label,initial}:{name:'upper'|'lower',label:string,initial?:Limit|null}){
  const [enabled,toggle]=useState(!!initial)
  return <fieldset style={{minWidth:0,border:'1px solid #c8dad5',borderRadius:12,margin:'12px 0'}}>
    <legend><label style={{display:'flex',alignItems:'center',gap:8,margin:0}}>
      <input type="checkbox" name={name} checked={enabled} onChange={e=>toggle(e.target.checked)}/>
      {label} 사용
    </label></legend>
    <div className="fields">
      <label>{label} 발생값 ({name==='upper'?'초과':'미만'})
        <input type="number" step="any" name={name+'Trip'} required disabled={!enabled} defaultValue={initial?.trip}/>
      </label>
      <label>{label} 복귀값 ({name==='upper'?'이하':'이상'})
        <input type="number" step="any" name={name+'Release'} required disabled={!enabled} defaultValue={initial?.release}/>
      </label>
      <label>{label} 지속 시간 (초)
        <input type="number" min={0} max={86400} name={name+'Hold'} required disabled={!enabled} defaultValue={initial?.hold_s??0}/>
      </label>
    </div>
  </fieldset>
}

export function Thresholds({points,busy,close,save}:{points:Sensor[],busy:boolean,close:()=>void,
  save:(pid:string,limits:Config & {revision:number})=>void}){
  const available=points.filter(s=>s.spec.unit!=='bool')
  const [id,pick]=useState(available[0]?.point_id)
  const row=available.find(s=>s.point_id===id)
  if(!row)return <p>숫자 센서가 없습니다.<button onClick={close}>닫기</button></p>
  const config=row.thresholds?.config
  return <form className="sensorForm" onSubmit={e=>{
    e.preventDefault()
    const form=new FormData(e.currentTarget)
    function read(name:string){
      if(!form.has(name))return null
      return {trip:Number(form.get(name+'Trip')),release:Number(form.get(name+'Release')),hold_s:Number(form.get(name+'Hold'))}
    }
    const upper=read('upper'), lower=read('lower')
    if(!upper&&!lower&&!confirm('이 센서의 사용자 지정 알림을 모두 끌까요?'))return
    save(id,{upper,lower,revision:row.thresholds?.revision??0})
  }}>
    <div className="top"><b>센서별 알림 기준</b><button type="button" onClick={close}>닫기</button></div>
    <label>알림 대상 센서<select value={id} onChange={e=>pick(e.target.value)} disabled={busy}>
      {available.map(s=><option key={s.point_id} value={s.point_id}>{s.name} · {s.point_id} ({s.spec.unit})</option>)}
    </select></label>
    <div className="sensorGuide">최근 값 {row.value==null?'없음':row.value+' '+row.spec.unit} · {row.state==='operating'?'운영 중':'운영 전환 후 평가 시작'}
      <br/>0초는 즉시 발생합니다. 지속 시간은 연속 측정값으로 확인하며, 복귀값에 도달해야 경보가 해제됩니다.
      <br/>기준을 변경하면 해당 방향의 기존 경보 판정을 끝내고 다음 측정부터 새 기준을 적용합니다.</div>
    <div key={id}>
      <Direction name="upper" label="상한" initial={config?.upper}/>
      <Direction name="lower" label="하한" initial={config?.lower}/>
    </div>
    <button value="save" disabled={busy}>알림 기준 저장</button>
  </form>
}

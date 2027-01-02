import * as React from 'react'
import {describe,type Format} from './RegisterFormat'

type Result={code:string,elapsed_ms:number,words:number[],exception?:number,value?:number,raw?:number}
export type SensorProbe={point_id:string,name:string,unit:string,revision:number,result?:Result,
  edge:Format&{driver:string,channel:number,device:number,link?:string,function?:number,multiplier:number}}
const errors:Record<string,string>={
  config:'현장 설정 없음 · 장비 ID와 회선 연결을 확인하세요.',
  timeout:'응답 없음 또는 유효하지 않은 응답 · 전원, 장치 번호와 통신 설정을 확인하세요.',
  connection:'연결 실패 · 현장 장비의 주소와 포트를 확인하세요.',
  rejected:'장비가 읽기를 거부했습니다. 기능 코드와 주소를 확인하세요.',
  short:'레지스터 개수 불일치 · 데이터 형식과 주소를 확인하세요.',
  changed:'센서 또는 현장 설정이 변경되었습니다. 다시 조회하세요.',
  io:'통신 실패 · 현장 포트 권한과 연결 상태를 확인하세요.',
  decode:'변환 실패 · 데이터 형식과 바이트 순서를 확인하세요.'
}
const example:SensorProbe={name:'온도 예시',point_id:'demo.room.env.temp',unit:'degC',revision:1,
  edge:{driver:'rtu',link:'line1',channel:17,device:2,function:4,data_type:'int16',multiplier:0.1},
  result:{code:'ok',elapsed_ms:38,words:[65511],raw:-25,value:-2.5}}

export function ProbeSummary({sensor}:{sensor:SensorProbe}){
  const {edge:e,result:r}=sensor
  return <div style={{overflowWrap:'anywhere'}}>
    <b>{sensor.name}</b> · {sensor.point_id}
    <div className="meta">{e.driver==='rtu'?'RS-485':'Modbus TCP'} · {e.link||'기본 장비'} · 장치 {e.device} · FC0{e.function??4} · 주소 {e.channel} · {describe(e)}</div>
    {r&&<>
      <div>{r.code==='ok'?'응답 정상':errors[r.code]||'진단 실패'} {r.exception!=null&&' · 예외 코드 '+r.exception}
        {r.code!=='config'&&r.code!=='changed'&&' · '+r.elapsed_ms+' ms'}</div>
      {!!r.words.length&&<div>원본 레지스터 {r.words.map((w,i)=>'['+(e.channel+i)+'] '+w+' (0x'+w.toString(16).toUpperCase().padStart(4,'0')+')').join(' · ')}</div>}
      {r.code==='ok'&&<div>환산값　{r.raw} × {e.multiplier} = <b>{Number(r.value?.toPrecision(10))} {sensor.unit}</b></div>}
    </>}
  </div>
}

export function Probe({sensors,disabled,trial,send}:{sensors:SensorProbe[],disabled:boolean,trial?:boolean,send:(sensor:SensorProbe,reason:string)=>void}){
  const [key,choose]=React.useState(''),[reason,change]=React.useState('')
  const selected=sensors.find(s=>s.point_id+'@'+s.revision===key)
  if(trial)return <details className="sensorGuide"><summary>Modbus 통신 진단 · 결과 예시</summary>
    <p>아래는 화면 확인용 예시입니다. 체험판에서는 현장 진단을 전송하지 않습니다.</p>
    <ProbeSummary sensor={example}/></details>
  return <div className="sensorGuide">
    <b>Modbus 통신 진단</b>
    {!sensors.length?<p>시험 또는 운영 상태의 Modbus TCP·RTU 센서가 필요합니다.</p>:<>
      <p>다음 상태 보고에서 전달합니다. 회선이 비면 한 번 읽고 결과를 아래 작업 이력에 표시합니다. 운영 측정값에는 포함되지 않습니다.</p>
      <label>진단 센서　<select style={{maxWidth:'100%'}} disabled={disabled} value={selected?key:''} onChange={e=>choose(e.target.value)}>
        <option value="">센서를 선택하세요</option>
        {sensors.map(s=><option key={s.point_id} value={s.point_id+'@'+s.revision}>{s.name} · {s.point_id}</option>)}
      </select></label>
      {selected&&<ProbeSummary sensor={selected}/>}
      <div className="alert-tools">
        <label>진단 사유　<input maxLength={120} value={reason} disabled={disabled} onChange={e=>change(e.target.value)} placeholder="예시) 온도 측정 지연"/></label>
        <button type="button" disabled={disabled||!selected||!reason.trim()} onClick={()=>selected&&send(selected,reason.trim())}>한 번 읽기</button>
      </div>
    </>}
  </div>
}

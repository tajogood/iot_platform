import * as React from 'react'
import type {SensorProbe} from './Probe'

type Line={driver:'modbus'|'rtu',current:string,allowed:string[]}
export type Catalog={revision:string,rows:Record<string,Line>}
export type LinkHistory={link:string,before:string,after:string,applied_revision?:string,code?:string}
const demo:Catalog={revision:'example',rows:{
  meter1:{driver:'modbus',current:'192.0.2.10:502',allowed:['192.0.2.10:502','192.0.2.11:1502']},
  line1:{driver:'rtu',current:'9600/N/1',allowed:[]}
}}
const choices=[
  ['1200','2400','4800','9600','19200','38400','57600','115200'],
  ['N','E','O'],['1','2']
]
const messages:Record<string,string>={read:'시험 읽기 실패 · 기존 설정 유지',changed:'현장 설정 또는 센서 변경',save:'저장 실패 · 현장 설정 확인 필요',ok:'시험 읽기 성공'}

export function LinkRecord({entry}:{entry:LinkHistory}){
  return <div>{entry.link||'기본 장비'} · {entry.before} → {entry.after} {entry.code&&messages[entry.code]}</div>
}

export function LinkSettings({catalog,sensors,trial,disabled,send}:{
  catalog?:Catalog,sensors:SensorProbe[],trial?:boolean,disabled:boolean,send:(link:string,after:string)=>void
}){
  const [selected,pick]=React.useState<string>(),[draft,set]=React.useState('')
  const rows=trial?demo.rows:catalog?.rows
  if(!rows||!Object.keys(rows).length)return <p>원격 통신 설정을 사용하려면 v1.9 이상 현장 콘솔에서 원격 변경을 허용하고 TCP 대상 또는 RS-485 회선을 등록하세요.</p>
  const link=selected??Object.keys(rows)[0], line=rows[link]
  if(!line)return null
  const value=draft||line.current
  const points=sensors.filter(s=>s.edge.driver===line.driver&&(s.edge.link||'')===link)
  const fields=value.split('/')
  return <div className="sensorGuide">
    <b>Modbus 통신 설정{trial?' · 체험용 예시':''}</b>
    <p>현장에서 허용한 설정으로 연결된 시험·운영 센서를 모두 읽어 보고 성공하면 저장합니다. 검사 중 해당 회선의 수집이 지연될 수 있습니다.</p>
    <div className="alert-tools">
      <label>장비 선택　<select value={link} onChange={e=>{pick(e.target.value);set('')}}>
        {Object.entries(rows).map(([key,r])=><option key={key} value={key}>{key||'기본 장비'} · {r.driver==='rtu'?'RS-485':'TCP'}</option>)}
      </select></label>
      {line.driver==='modbus'?<label>허용 주소　<select value={value} onChange={e=>set(e.target.value)}>
        {line.allowed.map(v=><option key={v}>{v}</option>)}
      </select></label>:choices.map((options,i)=><label key={i}>{['속도 (bps)','패리티','정지 비트'][i]}　
        <select value={fields[i]} onChange={e=>set(fields.map((v,j)=>i===j?e.target.value:v).join('/'))}>
          {options.map(v=><option key={v}>{v}</option>)}
        </select></label>)}
    </div>
    <p>현재 <b>{line.current}</b>　→　변경 예정 <b>{value}</b></p>
    {trial?<p>장비와 설정을 선택해 변경 내용을 미리 볼 수 있습니다. 실제 요청은 전송되지 않습니다.</p>:
      points.length?<details><summary>적용 대상 센서 {points.length}개</summary>
        {points.map(p=><div key={p.point_id}>{p.name} · {p.point_id}</div>)}</details>:<p>연결된 시험·운영 센서가 없습니다.</p>}
    <button type="button" disabled={!!trial||disabled||!points.length||value===line.current} onClick={()=>send(link,value)}>시험 후 적용</button>
  </div>
}

import * as React from 'react'
import {useEffect,useState} from 'react'
import {RegisterFormat,words,type Format} from './RegisterFormat'

const names={modbus:'Modbus TCP',rtu:'Modbus RTU · RS-485',bacnet:'BACnet/IP'}
type Driver=keyof typeof names
type Point={point_id:string,name:string,state:string,unit:string,ts:string|null,value:number|null,
  quality:string|null,recent:boolean,edge:Format&{link:string,driver:Driver,channel:number,device?:number,function?:number}}
type Report={links:Record<string,Driver>,boot:string,typed:boolean,reported:string,points:Point[]}
type Props={gid:string,trial?:boolean,api:(path:string,method?:string,body?:unknown)=>Promise<any>,refresh:()=>void}
const example:Report={links:{meter1:'modbus',line1:'rtu',ahu1:'bacnet'},boot:'demo',typed:true,reported:'',
  points:[{point_id:'site.a.power.kw',name:'소비 전력',unit:'kW',state:'operating',ts:'demo',value:18.3,quality:'good',recent:true,
    edge:{driver:'modbus',link:'meter1',channel:0,device:1,function:4,data_type:'float32'}}]}
function status(p:Point){
  if(!['testing','operating'].includes(p.state))return '수집 중지'
  if(!p.ts)return '첫 수신 대기'
  if(!p.recent)return '수신 지연'
  if(p.quality==='comm_error')return '통신 오류'
  return p.quality==='good'&&p.value!=null?p.value+' '+p.unit:'품질 확인 필요'
}
function address(p:Point){
  const e=p.edge
  if(e.driver==='bacnet')return 'Analog Value '+e.channel
  return '장치 '+(e.device??1)+' · FC0'+(e.function??4)+' · 주소 '+e.channel+(words(e)===2?'–'+(e.channel+1):'')
}

export function Commission({gid,api,trial=false,refresh}:Props){
  const [report,set]=useState<Report>()
  const [open,expand]=useState(false)
  const [protocol,filter]=useState('')
  const [query,search]=useState('')
  const [unused,onlyUnused]=useState(false)
  const [link,pick]=useState('')
  const [format,change]=useState<Format>({})
  const [busy,lock]=useState(false)
  const [error,fail]=useState('')
  const [created,track]=useState('')
  const [practice,show]=useState('')
  const path='/'+gid+'/commission'
  const driver=report?.links[link]
  const result=report?.points.find(p=>p.point_id===created)
  const list=Object.entries(report?.links||{}).filter(([id,d])=>(!protocol||protocol===d)&&id.includes(query.trim().toLowerCase())&&(!unused||!points(id).length))
  function points(id:string):Point[]{return report?.points.filter(p=>p.edge.link===id&&p.edge.driver===report.links[id])||[]}
  function reset(){
    pick('');track('');show('');change({});fail('')
  }
  async function load(){
    lock(true);fail('')
    try{
      const next:Report=trial?example:await api(path)
      if(link&&!created&&(report?.boot!==next.boot||driver!==next.links[link]))reset()
      set(next)
    }catch(e){fail((e as Error).message);if(!created)set(undefined)}
    finally{lock(false)}
  }
  useEffect(()=>{
    if(!open||!created||(result?.recent&&result.quality==='good')||trial)return
    let active=true
    let timer:number
    async function check(){
      try{
        const next:Report=await api(path)
        if(active){set(next);fail('')}
      }catch(e){if(active)fail((e as Error).message)}
      if(active)timer=window.setTimeout(check,10000)
    }
    timer=window.setTimeout(check,5000)
    return ()=>{active=false;window.clearTimeout(timer)}
  },[created,open,result?.quality,result?.recent,trial,path])
  async function submit(e:React.FormEvent<HTMLFormElement>){
    e.preventDefault()
    if(!report||busy||!driver)return
    const data=new FormData(e.currentTarget)
    const num=(key:string)=>Number(data.get(key))
    const channel=num('channel'),device=num('device')||1,fc=num('function')||4
    const edge={link,driver,channel,device,function:fc,multiplier:num('multiplier'),...format}
    const point_id=String(data.get('point_id'))
    const sensor={name:data.get('name'),point_id,gateway_id:gid,source:'push',address:0,edge,
      unit:data.get('unit'),interval_s:num('period')}
    fail('');show('')
    const conflict=points(link).find(({edge:p})=>driver==='bacnet'?p.channel===channel:
      (p.device??1)===device&&(p.function??4)===fc&&p.channel<channel+words(edge)&&channel<p.channel+words(p))
    if(conflict){fail('이미 배정된 주소입니다 · '+conflict.name);return}
    if(trial){show(point_id+' · '+sensor.name+' · '+sensor.unit+' · '+sensor.interval_s+'초 주기');return}
    lock(true)
    try{
      await api(path,'POST',{boot:report.boot,sensor})
      track(point_id);refresh()
    }catch(e){fail((e as Error).message)}
    finally{lock(false)}
  }
  return <details className="autoRules" onToggle={e=>{
    const next=e.currentTarget.open
    expand(next)
    if(next&&!busy)void load()
  }}>
    <summary>현장 장비 탐색 · 센서 등록 마법사</summary>
    <div className="outputs">
      {trial&&<p>체험용 장비 3대 · 등록 내용을 미리 볼 수 있습니다. 장비 통신과 저장은 실행되지 않습니다.</p>}
      <div className="choices"><b>{created?'3 / 3　시험 결과':link?'2 / 3　센서 설정':'1 / 3　장비 선택'}</b>
        <button type="button" disabled={busy} onClick={load}>{busy?'처리 중…':'최근 보고 조회'}</button>
        {link&&<button type="button" disabled={busy} onClick={reset}>장비 목록으로</button>}
      </div>
      {error&&<p role="alert">{error}</p>}
      {created?<div role="status">
        <p><b>{created}</b> 시험 등록 완료 · {result?status(result):'첫 수신 대기'}</p>
        {result?.ts&&<p>최근 측정 {new Date(result.ts).toLocaleString('ko-KR')}</p>}
        <p>{result?.recent&&result.quality==='good'?'측정값과 단위를 확인한 뒤 센서 관리에서 운영으로 전환하세요.':
          result?.quality==='comm_error'?'현장 결선과 장치 번호, 주소를 확인하세요. 센서 관리에서 설정을 변경할 수 있습니다.':
          '게이트웨이가 다음 동기화에서 수집을 시작합니다. 이 화면에서 수신 결과가 자동 갱신됩니다.'}</p>
      </div>:report&&!link?<>
        <p>게이트웨이가 보고한 장비 ID와 회선만 표시합니다. 등록된 센서의 최근 측정값으로 통신 상태를 확인하세요.</p>
        {!trial&&<p>마지막 보고 {new Date(report.reported).toLocaleString('ko-KR')}</p>}
        <div className="fields">
          <label>통신 방식<select value={protocol} onChange={e=>filter(e.target.value)}>
            <option value="">전체</option>{Object.entries(names).map(([key,name])=><option key={key} value={key}>{name}</option>)}
          </select></label>
          <label>장비 ID 검색<input placeholder="예: meter1" value={query} onChange={e=>search(e.target.value)}/></label>
        </div>
        <label className="choices"><input type="checkbox" checked={unused} onChange={e=>onlyUnused(e.target.checked)}/>센서 미등록 장비만 보기 · 검색 결과 {list.length}개</label>
        {!Object.keys(report.links).length?<p>현장 콘솔에서 장비 추가 후 장비 ID를 지정하고 저장하세요.</p>:!list.length&&<p>검색 조건에 맞는 장비가 없습니다.</p>}
        <div className="scroll">{list.map(([id,d])=>{
          const rows=points(id)
          const live=rows.filter(p=>['testing','operating'].includes(p.state)&&p.recent&&p.quality==='good')
          return <div key={id} className="outputLine">
            <div><b>{id}</b>　{names[d]}<br/>{rows.length?'정상 수신 '+live.length+' / '+rows.length+'개':'미등록 · 통신 미확인'}</div>
            <button disabled={busy} type="button" onClick={()=>pick(id)}>선택</button>
          </div>
        })}</div>
      </>:report&&driver&&<>
        <p><b>{link}　{names[driver]}</b></p>
        {points(link).map(p=><div className="outputLine" key={p.point_id}><div>{p.name} · {address(p)}</div><b>{status(p)}</b></div>)}
        <form onSubmit={submit} onChange={()=>{show('');fail('')}}>
          <fieldset disabled={busy} className="fields">
            <label>센서 이름<input required maxLength={80} name="name" placeholder="예: 냉각수 온도"/></label>
            <label>포인트 ID<input required name="point_id" maxLength={150} pattern="[a-z][a-z0-9_]*([.][a-z][a-z0-9_]*){3}"
              defaultValue={'site.'+gid.replace(/-/g,'_')+'.'+link.replace(/-/g,'_')+'.sensor'+(points(link).length+1)}/></label>
            {driver!=='bacnet'&&<label>장치 번호<input required type="number" min="1" max="247" name="device" defaultValue="1"/></label>}
            {driver==='rtu'&&<label>기능 코드<select name="function"><option value="4">FC04 · 입력</option><option value="3">FC03 · 보유</option></select></label>}
            <label>{driver==='bacnet'?'Analog Value 인스턴스':driver==='modbus'?'FC04 시작 주소 (0부터)':'시작 주소 (0부터)'}
              <input required type="number" name="channel" min="0" max={65536-words(format)}/></label>
            {driver!=='bacnet'&&report.typed&&<RegisterFormat value={format} onChange={change}/>}
            <label>배율<input required type="number" step="any" min="0.000000001" max="1000000" name="multiplier" defaultValue="1"/></label>
            <label>단위<select name="unit">{['count','degC','%','ppm','kW','kWh','m3','ug/m3','bool'].map(u=><option key={u}>{u}</option>)}</select></label>
            <label>수집 주기(초)<input required type="number" min="1" max="3600" name="period" defaultValue="60"/></label>
          </fieldset>
          <p>시험 등록하면 다음 동기화부터 주기적으로 읽습니다. 운영 전환은 센서 관리에서 진행하세요.</p>
          <button type="submit" disabled={busy}>{trial?'등록 내용 미리보기':'시험 등록 후 첫 수신 확인'}</button>
          {practice&&<p role="status">미리보기 · {practice}</p>}
        </form>
      </>}
    </div>
  </details>
}

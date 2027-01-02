import {Incidents} from './Incidents'
import {Commission} from './Commission'
import {OpcUa} from './OpcUa'
import {Failover} from "./Failover"
import {Fleet} from "./Fleet"
import {Downloads} from './Downloads'
import {Remote} from './Remote'
import {Diagnostics} from './Diagnostics'
import {useDevices} from './DeviceTree'
import { Controls } from './Controls'
import * as React from 'react'
import {useState,useEffect} from 'react'
import './gateways.css'

type Point = {period?:number,name:string,point_id:string,unit:string,ts:string|null,value:number|null,quality:string,state:string}
type Gateway = {queue?:Delivery,name:string,gateway_id:string,location:string,enabled:boolean,protocol:string,
  status:string,timeout_s:number,revision:number,last_seen:string|null,points:Point[]}
const date=(t:string|null)=>t?new Date(t).toLocaleString('ko-KR'):'—'
const states:Record<string,string>={registered:'등록',testing:'시험 중',operating:'운영',maintenance:'점검',disabled:'중지'}
const base='/api/v1/manage/gateways'
type Delivery={watches?:number|null,fast_count?:number,pending:number,retrying?:number,held?:number,recovered?:number,oldest_s?:number,last_ack?:string|null,reported_at:string,stale:boolean}
function DeliverySummary({gateway:g,trial=false}:{gateway:Gateway,trial?:boolean}){
  const q=g.queue
  const operating=g.points.filter(p=>p.state==='operating')
  const missing=operating.filter(p=>!p.ts||Date.now()-Date.parse(p.ts)>Math.max(15,3*(p.period||60))*1000)
  const invalid=operating.filter(p=>!missing.includes(p)&&p.quality!=='good')
  const attention=missing.length||invalid.length||q?.stale||q?.held||q?.retrying
  return <details className="deliveryBox" data-check={!!attention}>
    <summary>수집 상태　운영 {operating.length}개 · 미수신/지연 {missing.length}개 · 품질 이상 {invalid.length}개
      <b>{q?(q.stale?'이전 보고 · ':'')+'전송 대기 '+q.pending+'건'+(q.held?' · 보류 '+q.held+'건':''):trial?'체험판 · 전송 대기열 미연결':'대기열 보고 없음'}</b>
    </summary>
    <div>운영 센서의 최근 측정 시각을 기준으로 수집 주기 3배와 15초 중 긴 시간을 초과하면 지연으로 표시합니다.</div>
    {missing.length>0&&<div>미수신/지연 · {missing.map(p=>p.name).join(', ')}</div>}
    {invalid.length>0&&<div>품질 이상 · {invalid.map(p=>p.name).join(', ')}</div>}
    {trial&&g.protocol!=='MQTT'&&<div>오프라인 운영 예시 · 중앙 통신 단절 중 온도가 30°C 이상이면 60초 주기를 10초로 줄이고, 27°C 이하가 되면 원래 주기로 복귀합니다. 현장 콘솔에서 설정할 수 있습니다.</div>}
    {q?<><div>대기열 보고 {date(q.reported_at)} {q.stale&&' · 보고가 오래되어 현재 상태와 다를 수 있습니다.'}</div>
      {q.watches!=null&&<div>현장 오프라인 규칙 {q.watches}개 · 보고 직전 집중 수집 {q.fast_count??0}개 · 현장 콘솔에서 설정</div>}
      <div>재시도 대기 {q.retrying??'—'}건 · 보류 {q.held??'—'}건 · 재시도 성공 누계 {q.recovered??'—'}건</div>
      <div>최장 대기 {q.oldest_s??'—'}초 · 마지막 저장 확인 {date(q.last_ack??null)}</div>
      {!!q.held&&<div>장비의 전송 프로그램에서 보류 ID와 오류 코드를 확인하세요. 원본은 장비에 남아 있습니다.</div>}
    </>:<div>{trial?'가상 장비는 실제 로컬 저장소와 연결되지 않습니다.':'대기열 상태를 보고하는 전송 프로그램이 필요합니다.'} 연결하면 대기 건수, 재시도, 보류, 마지막 저장 확인 시각을 볼 수 있습니다.</div>}
  </details>
}

export function Gateways(){
  const [rows,setRows]=useState<Gateway[]>([])
  const [editor,edit]=useState<Gateway|null|undefined>()
  const [issued,issue]=useState<{id:string,token:string}>()
  const [error,fail]=useState('')
  const [busy,lock]=useState(false)
  const [layout,setLayout]=useState<Parameters<typeof useDevices>[0]>()
  const nav=useDevices(layout,rows,undefined)
  const [credentials,setCredentials]=useState<{actor:string,key:string}>()
  const [manual,ask]=useState(false)
  const [selected,select]=useState('')
  const [control,toggle]=useState('')
  const [remote,inspect]=useState('')
  async function api(path='',method='GET',body?:unknown){
    const headers:Record<string,string>={'Content-Type':'application/json','X-Sensor-Console':'1'}
    if(credentials){
      headers['X-Admin-Key']=credentials.key
      headers['X-Actor']=credentials.actor
    }
    const response=await fetch(path.startsWith('inventory')?'/api/v1/manage/'+path:base+path,{method,headers,body:JSON.stringify(body),cache:'no-store'})
    if([401,403].includes(response.status)){
      ask(true);setLayout(undefined);setRows([]);issue(undefined);edit(undefined)
      throw Error('관리자 계정으로 조회하세요.')
    }
    if(!response.ok){
      const info=await response.json()
      throw Error(typeof info.detail==='string'?info.detail:'장비 ID와 입력값을 확인하세요.')
    }
    return response.json()
  }
  const generation=React.useRef(0)
  async function refresh(){
    const seq=++generation.current
    try{
      const [result,places]=await Promise.all([api(),api('inventory').catch(()=>undefined)])
      if(seq===generation.current){setRows(result);setLayout(places);ask(false)}
    }catch(e){if(seq===generation.current)fail((e as Error).message)}
  }
  useEffect(()=>{
    void refresh()
    const timer=setInterval(()=>{if(!document.hidden)void refresh()},15000)
    return ()=>{clearInterval(timer);generation.current++}
  },[credentials])
  async function save(row:Gateway|null,action:string,form?:HTMLFormElement){
    if(action==='rotate'&&!confirm('기존 키가 즉시 만료됩니다. 새 키를 발급할까요?'))return
    if(action==='pause'&&!confirm('이 장비에 연결된 모든 센서의 수신을 중지할까요?'))return
    const data=form?Object.fromEntries(new FormData(form)):row!
    const id=String(data.gateway_id)
    lock(true);fail('')
    try{
      const result=await api(row?'/'+id:'',row?'PUT':'POST',{
        name:data.name,location:data.location,timeout_s:Number(data.timeout_s),
        ...(row?{revision:row.revision,action}:{gateway_id:id})
      })
      if(result.token)issue({id,token:result.token})
      edit(undefined);select(id);if(!row)nav.reset();await refresh()
    }catch(e){fail((e as Error).message)}finally{lock(false)}
  }
  const online=rows.filter(r=>r.status==='연결됨').length
  const visible=rows.filter(r=>nav.ids.has(r.gateway_id))
  return <div className="console alerts panel fleet">
    <div className={manual?'':'dtGrid'}>
    {!manual&&nav.tree(n=>{select(n.gid||'');toggle('');edit(undefined)},busy,async body=>{
      lock(true);fail('')
      try{
        await api('inventory/placements','PUT',body)
        select('');toggle('');edit(undefined)
        await refresh()
      }finally{lock(false)}
    })}
    <div>
    {!manual&&<div className="dtPath">{nav.selected.path.join(' / ')||'전체 장비'} · {visible.length}대</div>}
    <div className="sensorHead"><b>게이트웨이 {rows.length}대 · 연결 {online}대</b>
      <button onClick={()=>{fail('');void refresh()}}>새로고침</button>
      <button value="new" disabled={busy||manual||!!issued} onClick={()=>{nav.reset();edit(null);fail('')}}>+ 게이트웨이 등록</button>
    </div>
    <Downloads/>
    {!manual&&<Failover api={api}/>}
    {!manual&&<Fleet rows={rows} visible={visible.map(r=>r.gateway_id)} api={api}/>}
    {manual&&<form onSubmit={e=>{e.preventDefault();fail('')
      const d=new FormData(e.currentTarget)
      setCredentials({actor:String(d.get('actor')),key:String(d.get('key'))})}}>
      <label>작업자 ID<input required name="actor"/></label>
      <label>관리자 키<input type="password" required name="key"/></label><button value="login">조회</button></form>}
    {error&&<p role="alert">{error}</p>}
    {issued&&<div className="issued"><b>{issued.id} · 장비 키는 한 번만 표시됩니다</b>
      <p>장비의 X-Gateway-Key 헤더에 설정하세요. 분실 시 재발급해야 합니다.</p>
      <code>{issued.token}</code>
      <button onClick={()=>issue(undefined)}>키 확인 완료</button></div>}
    {editor!==undefined&&<form key={editor?.gateway_id||'new'} onSubmit={e=>{e.preventDefault();void save(editor,'edit',e.currentTarget)}}>
      <b>{editor?'게이트웨이 수정':'HTTP PUSH 게이트웨이 등록'}</b>
      <div className="fields">
        <label>게이트웨이 ID<input required name="gateway_id" readOnly={!!editor} defaultValue={editor?.gateway_id}
          placeholder="gw-02" pattern="[a-z][a-z0-9_\\-]{1,47}" title="영문 소문자로 시작하는 2~48자 영문 소문자, 숫자, 하이픈, 밑줄"/></label>
        <label>장비명<input required name="name" maxLength={80} defaultValue={editor?.name} placeholder="1동 수집기"/></label>
        <label>설치 위치<input name="location" maxLength={120} defaultValue={editor?.location}/></label>
        <label>지연 기준 (초)<input type="number" required min={30} max={86400} name="timeout_s" defaultValue={editor?.timeout_s||180}/></label>
      </div>
      <button value="save" disabled={busy}>{editor?'수정 저장':'등록 및 키 발급'}</button>
      <button type="button" onClick={()=>edit(undefined)}>취소</button>
    </form>}
    <div className="sensorGuide">15초마다 갱신 · 센서 관리에서 HTTP PUSH를 선택하고 장비에 센서를 연결하세요.</div>
    {!manual&&!visible.length&&<p>해당 위치 또는 검색 조건에 맞는 게이트웨이가 없습니다.</p>}
    {visible.map(r=><div className="gateway" key={r.gateway_id}>
      <div className="sensorHead"><b>{r.name} · {r.gateway_id}</b><span className={r.status==='연결됨'?'online':''}>{r.status}</span></div>
      <div className="meta">{r.protocol}　{r.location||'위치 미지정'}　·　마지막 수신 {date(r.last_seen)}　·　지연 기준 {r.timeout_s}초</div>
      <DeliverySummary gateway={r}/>
      {r.protocol!=="MQTT"&&<Incidents gid={r.gateway_id} api={api}/>}
      {r.protocol!=="MQTT"&&<Commission gid={r.gateway_id} api={api} refresh={refresh}/>}
      {r.protocol!=="MQTT"&&<OpcUa gid={r.gateway_id} api={api}/>}
      <button aria-expanded={remote===r.gateway_id} onClick={()=>inspect(remote===r.gateway_id?"":r.gateway_id)}>원격 관리</button>
      {remote===r.gateway_id&&<Remote gid={r.gateway_id} api={api}/>}
      <button onClick={()=>select(selected===r.gateway_id?'':r.gateway_id)} aria-expanded={selected===r.gateway_id}>연결 센서 {r.points.length}개 {selected===r.gateway_id?'접기':'보기'}</button>
      {r.protocol!=='MQTT'&&<>
        <button aria-expanded={control===r.gateway_id} onClick={()=>toggle(control===r.gateway_id?'':r.gateway_id)}>장비 제어</button>
        <button disabled={busy} onClick={()=>edit(r)}>수정</button>
        <button disabled={busy||!!issued} onClick={()=>void save(r,'rotate')}>키 재발급</button>
        <button disabled={busy} onClick={()=>void save(r,r.enabled?'pause':'resume')}>{r.enabled?'수신 중지':'수신 재개'}</button>
      </>}
      {control===r.gateway_id&&<Controls gid={r.gateway_id} api={api}/>}
      {selected===r.gateway_id&&<>
        <Diagnostics gid={r.gateway_id} channels={r.points} actor={credentials?.actor} adminKey={credentials?.key}/>
        <code>{r.protocol==='MQTT'?'sites/demo/gateways/gw-01/readings':'POST /api/v1/gateways/'+r.gateway_id+'/readings'}</code>
        {!!r.points.length&&<div className="scroll"><table><thead><tr><th>센서</th><th>상태</th><th>최근 값</th><th>품질</th><th>측정 시각</th></tr></thead>
          <tbody>{r.points.map(p=><tr key={p.point_id}><td>{p.name}<br/>{p.point_id}</td><td>{states[p.state]}</td>
          <td>{p.value==null?'—':p.value+' '+p.unit}</td><td>{p.quality||'—'}</td><td>{date(p.ts)}</td></tr>)}</tbody></table></div>}
      </>}
    </div>)}
    </div></div>
  </div>
}

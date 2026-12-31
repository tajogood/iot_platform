import * as React from 'react'
import {useEffect,useState} from 'react'
import './alarmTools.css'

type Sensor={point_id:string,name:string,unit:string}
type Policy={name:string,level:string,hold:number,repeat:number,mode:string,terms:{pid:string,op:string,value:number}[]}
type Catalog={points:Sensor[],rules:{id:number,config:Policy}[]}
export const levels=['긴급','경고','주의']
export function priority(a:{code:string,detail:{level?:string}}){
  return a.detail.level||(['fire','fire_fault','leak','gateway'].includes(a.code)?'긴급':
    ['power','hvac','exhibit'].includes(a.code)?'주의':'경고')
}
export async function request(path:string,method='GET',data?:unknown){
  const r=await fetch('/api/v1/manage/sensors/alarm-'+path,{method,cache:'no-store',
    headers:{'X-Sensor-Console':'1','Content-Type':'application/json'},body:JSON.stringify(data),signal:AbortSignal.timeout(9000)})
  const value=await r.json()
  if(!r.ok)throw Error(typeof value.detail==='string'?value.detail:'규칙 값과 관리자 권한을 확인하세요.')
  return value
}
export function Policies({refresh}:{refresh:()=>void}){
  const [catalog,set]=useState<Catalog>()
  const [busy,lock]=useState(false)
  const [msg,report]=useState('')
  async function load(){set(await request('policies'))}
  useEffect(()=>{void load().catch(e=>report(e.message))},[])
  async function save(form?:HTMLFormElement,id?:number){
    lock(true);report('')
    try{
      if(form){
        const data=new FormData(form)
        const get=(k:string)=>String(data.get(k))
        const terms=[0,1].map(i=>({pid:get('pid'+i),op:get('op'+i),value:+get('val'+i)}))
        if(terms[0].pid===terms[1].pid)throw Error('서로 다른 센서를 선택하세요.')
        await request('policies','POST',{name:get('name').trim(),mode:get('mode'),level:get('level'),hold:+get('hold'),repeat:+get('repeat'),terms})
        form.reset()
      }else await request('policies/'+id,'DELETE')
      await load();refresh();report(form?'복합 규칙을 저장했습니다.':'규칙을 삭제했습니다.')
    }catch(e){report((e as Error).message)}
    finally{lock(false)}
  }
  return <div className="apBox">
    <b>복합 경보 규칙</b>
    <p>운영 중인 숫자 센서 두 개를 선택하세요. 수신이 끊겨 판정할 수 없으면 기존 경보를 유지합니다.</p>
    {catalog&&catalog.rules.map(({id,config:c})=><div className="apRule" key={id}>
      <b>{c.level} · {c.name}</b>
      <div>{c.terms.map(t=>(catalog.points.find(p=>p.point_id===t.pid)?.name||t.pid)+(t.op==='gt'?' > ':' < ')+t.value).join(c.mode==='all'?' 그리고 ':' 또는 ')} · {c.hold}초 지속 · {c.repeat?c.repeat+'분마다 표시':'반복 없음'}</div>
      <button disabled={busy} onClick={()=>{if(confirm(c.name+' 규칙을 삭제하고 해당 경보 판정을 종료할까요?'))void save(undefined,id)}}>규칙 삭제</button>
    </div>)}
    {catalog&&(catalog.points.length<2?<p>사용 가능한 센서가 2개 미만입니다.</p>:<form onSubmit={e=>{e.preventDefault();void save(e.currentTarget)}}>
      <div className="fields">
        <label>규칙 이름<input name="name" required maxLength={60} placeholder="예) 고온 및 환기 부족"/></label>
        <label>경보 등급<select name="level" defaultValue="경고">{levels.map(l=><option key={l}>{l}</option>)}</select></label>
        <label>결합 방식<select name="mode"><option value="all">모두 충족 (AND)</option><option value="any">하나 이상 (OR)</option></select></label>
      </div>
      {[0,1].map(i=><div key={i} className="fields">
        <label>센서 {i+1}<select required name={'pid'+i} defaultValue={catalog.points[i].point_id}>{catalog.points.map(p=><option key={p.point_id} value={p.point_id}>{p.name} · {p.unit}</option>)}</select></label>
        <label>조건 {i+1}<select name={'op'+i}><option value="gt">초과</option><option value="lt">미만</option></select></label>
        <label>기준값 {i+1}<input type="number" step="any" required name={'val'+i}/></label>
      </div>)}
      <div className="fields"><label>지속 시간(초)<input name="hold" type="number" min="0" max="86400" defaultValue="0" required/></label>
      <label>화면 반복 알림(분) · 0은 끄기<input name="repeat" type="number" min="0" max="1440" defaultValue="5" required/></label></div>
      <button value="save" disabled={busy}>복합 규칙 저장</button>
    </form>)}
    <div aria-live="polite">{msg}</div>
  </div>
}
type Entry={actor:string,note:string,action:string,at:string}
export function Timeline({id,stage}:{id:number,stage:string}){
  const [events,set]=useState<Entry[]>()
  const [error,fail]=useState('')
  useEffect(()=>{
    let live=true
    request('events/'+id).then(r=>{if(live)set(r.actions)}).catch(e=>{if(live)fail(e.message)})
    return ()=>{live=false}
  },[id,stage])
  return <div className="apLog"><b>처리 이력 · #{id}</b>
    {error||(!events?'조회 중…':events.map((e,i)=><p key={i}>
      {new Date(e.at).toLocaleString('ko-KR',{timeZone:'Asia/Seoul'})} · {e.actor} · {({open:'발생',acknowledged:'확인',acted:'조치',recovered:'판정 종료',closed:'종료'} as Record<string,string>)[e.action]||e.action}<br/>{e.note}
    </p>))}
  </div>
}

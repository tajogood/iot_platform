import * as React from 'react'
import {useEffect,useState} from 'react'
import './inventory.css'

export type Place={id:number,name:string,parent_id:number|null,depth:number,revision:number,path:string,ancestors:number[]}
type Asset={key:string,name:string,kind:string,zone_id:number|null,revision:number,points:{point_id:string,name:string}[]}
type Audit={actor:string,kind:string,happened_at:string,detail:Record<string,string>}
type Data={nodes:Place[],assets:Asset[],history:Audit[]}
const labels=['전체','고객사','사업장','구역']

export function Inventory(){
  const [data,set]=useState<Data>({nodes:[],assets:[],history:[]})
  const [scope,pick]=useState(0)
  const [selected,select]=useState<string[]>([])
  const [destination,target]=useState('')
  const [search,query]=useState('')
  const [busy,lock]=useState(false)
  const [error,fail]=useState('')
  const [message,notify]=useState('')
  const [renaming,rename]=useState(false)
  const [manual,ask]=useState(false)
  const [credentials,auth]=useState<Record<string,string>>({})
  const {nodes,assets}=data
  const lookup=new Map(nodes.map(n=>[n.id,n]))
  const current=lookup.get(scope)
  const depth=current?.depth||0
  function change(id:number){
    pick(id);select([]);rename(false);query('');notify('');fail('')
    target(lookup.get(id)?.depth===3?String(id):'')
  }
  async function request(path='',method='GET',body?:unknown){
    const res=await fetch('/api/v1/manage/inventory'+path,{method,headers:{'Content-Type':'application/json','X-Sensor-Console':'1',...credentials},
      body:JSON.stringify(body),cache:'no-store',signal:AbortSignal.timeout(10000)})
    if([401,403].includes(res.status)){ask(true);set({nodes:[],assets:[],history:[]});throw Error('관리자 권한이 필요합니다.')}
    const result=await res.json()
    if(!res.ok)throw Error(typeof result.detail==='string'?result.detail:'입력값을 확인하세요.')
    return result
  }
  async function run(action?:()=>Promise<{id?:number,moved?:number}>){
    lock(true);fail('');notify('')
    try{
      const result=await action?.()
      const next:Data=await request()
      set(next);ask(false);select([]);rename(false)
      if(result?.id){pick(result.id);query('');target(next.nodes.find(n=>n.id===result.id)?.depth===3?String(result.id):'')}
      if(result)notify(result.moved==null?'저장했습니다.':result.moved+'대 배치 변경 완료')
    }catch(e){fail((e as Error).message)}finally{lock(false)}
  }
  useEffect(()=>{void run()},[credentials])
  const match=(a:Asset,id:number)=>id===0||(id===-1?a.zone_id===null:lookup.get(a.zone_id||0)?.ancestors.includes(id))
  const visible=assets.filter(a=>match(a,scope)&&[a.name,a.key,a.kind,...a.points.flatMap(p=>[p.name,p.point_id])].join(' ').toLowerCase().includes(search.trim().toLowerCase()))
  const zones=nodes.filter(n=>n.depth===3)
  const chosen=assets.filter(a=>selected.includes(a.key))
  const sensorCount=chosen.reduce((sum,a)=>sum+a.points.length,0)
  function branch(parent:number|null):React.ReactNode{
    return nodes.filter(n=>n.parent_id===parent).map(n=><React.Fragment key={n.id}>
      <button disabled={busy} aria-pressed={scope===n.id} style={{paddingLeft:12+(n.depth-1)*18}} onClick={()=>change(n.id)}>
        {n.name} <small>{assets.filter(a=>match(a,n.id)).length}</small>
      </button>{branch(n.id)}
    </React.Fragment>)
  }
  return <div className="inventory alerts">
    <div className="alert-tools"><b>고객사 {nodes.filter(n=>n.depth===1).length} · 사업장 {nodes.filter(n=>n.depth===2).length} · 구역 {zones.length}</b>
      <button disabled={busy} onClick={()=>run()}>새로고침</button></div>
    {error&&<p role="alert">{error}</p>}{message&&<p role="status">{message}</p>}
    {manual?<form onSubmit={e=>{e.preventDefault();const f=new FormData(e.currentTarget)
      auth({'X-Actor':String(f.get('actor')),'X-Admin-Key':String(f.get('key'))})}}>
      <label>작업자 ID<input required name="actor"/></label><label>관리자 키<input required type="password" name="key"/></label>
      <button value="login">조회</button></form>:<>
    <div className="inventoryLayout">
      <div className="panel tree">
        <b>사업장 목록</b>
        <button disabled={busy} aria-pressed={scope===0} onClick={()=>change(0)}>전체 <small>{assets.length}</small></button>
        <button disabled={busy} aria-pressed={scope===-1} onClick={()=>change(-1)}>미배정 <small>{assets.filter(a=>!a.zone_id).length}</small></button>
        {branch(null)}
        <button className="addOrg" disabled={busy} onClick={()=>change(0)}>+ 고객사 추가</button>
      </div>
      <div className="panel placement">
        <div className="top"><b>{current?.path||(scope===-1?'미배정':'전체 장비')}</b>
          {current&&<button disabled={busy} onClick={()=>rename(!renaming)}>{renaming?'취소':'이름 변경'}</button>}
        </div>
        {(renaming||depth<3)&&scope>=0&&<form key={scope+String(renaming)} className="fields" onSubmit={e=>{
          e.preventDefault();const name=String(new FormData(e.currentTarget).get('name')).trim()
          void run(()=>renaming&&current?request('/nodes/'+scope,'PUT',{name,revision:current.revision}):request('/nodes','POST',{name,parent_id:scope||null}))
        }}>
          <label>{labels[renaming?depth:depth+1]}명<input name="name" maxLength={80} required defaultValue={renaming?current?.name:''}/></label>
          <button value="save" disabled={busy}>{renaming?'변경 저장':labels[depth+1]+' 등록'}</button>
        </form>}
        <div className="sensorGuide">게이트웨이는 연결 센서와 함께 이동합니다. 직접 PUSH와 외부 MQTT 센서는 개별로 배치합니다.</div>
        <label>장비 찾기<input type="search" value={search} onChange={e=>{query(e.target.value);select([])}} placeholder="장비명, 센서명 또는 ID"/></label>
        <div className="scroll"><table><thead><tr><th>선택</th><th>장비 / 센서</th><th>구역</th><th>연결 센서</th></tr></thead>
          <tbody>{visible.map(a=><tr key={a.key}>
            <td><input aria-label={a.key} type="checkbox" disabled={busy} checked={selected.includes(a.key)} onChange={e=>select(e.target.checked?[...selected,a.key]:selected.filter(k=>k!==a.key))}/></td>
            <td><b>{a.name}</b><br/><small>{a.kind} · {a.key.split(':')[1]}</small></td>
            <td>{lookup.get(a.zone_id||0)?.path||'미배정'}</td>
            <td>{a.kind==='게이트웨이'?<details><summary>{a.points.length}개</summary>
              {a.points.map(p=><div key={p.point_id}>{p.name} · {p.point_id}</div>)}</details>:'직접 연결'}</td>
          </tr>)}</tbody></table></div>
        {!visible.length&&<p>{scope>0?'해당 장비가 없습니다. 전체 또는 미배정에서 장비를 선택해 배치하세요.':'조건에 맞는 장비가 없습니다.'}</p>}
        <div className="fields">
          <label>배치할 구역<select disabled={busy} value={destination} onChange={e=>target(e.target.value)}>
            <option value="">구역 선택</option><option value="none">미배정으로 이동</option>
            {zones.map(n=><option key={n.id} value={n.id}>{n.path}</option>)}</select></label>
          <button value="move" disabled={!destination||!chosen.length||busy||chosen.length>500} onClick={()=>{
            const zone_id=destination==='none'?null:Number(destination)
            if(chosen.some(a=>a.zone_id&&a.zone_id!==zone_id)&&!confirm('기존 배치가 변경됩니다. 센서 '+sensorCount+'개를 포함해 이동할까요?'))return
            void run(()=>request('/placements','PUT',{zone_id,assets:chosen.map(({key,revision})=>({key,revision}))}))
          }}>선택 장비 배치</button>
        </div>
        <small>선택 {chosen.length}대 / 최대 500대 · 포함 센서 {sensorCount}개</small>
      </div>
    </div>
    <div className="panel"><b>최근 변경 이력</b>
      <div className="scroll"><table><thead><tr><th>시각</th><th>작업자</th><th>작업</th><th>대상</th><th>변경 내용</th></tr></thead>
      <tbody>{data.history.map((h,i)=><tr key={i}><td>{new Date(h.happened_at).toLocaleString('ko-KR')}</td>
        <td>{h.actor}</td><td>{h.kind}</td><td>{h.detail.name}</td>
        <td>{h.detail.destination?h.detail.origin+' → '+h.detail.destination:h.detail.old?h.detail.old+' → '+h.detail.name:'등록'}</td></tr>)}</tbody></table></div>
    </div></>}
  </div>
}

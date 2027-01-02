import * as React from 'react'
import {useState} from 'react'

type Tag={key:string,path:string,kind:string}
type Catalog={state:string,tags:Tag[],linked:Record<string,string>,limited?:boolean}
type Draft={name:string,unit:string,point_id:string}
type Props={gid:string,trial?:boolean,api:(path:string,method?:string,body?:unknown)=>Promise<any>}
const messages:Record<string,string>={
  stale:'게이트웨이가 비활성 상태이거나 최근 125초 동안 보고가 없습니다.',
  off:'현장 콘솔에서 OPC UA 서버 주소를 저장한 뒤 다음 상태 보고를 기다리세요.',
  dependency:'현장 PC에 v1.13 이상 설치 패키지와 의존성을 설치하세요.',
  error:'탐색 실패 · 현장 서버 주소, 인증서, 익명 읽기 권한을 확인하세요. 30초 후 재시도합니다.',
  loading:'현장에서 태그를 탐색하고 있습니다. 다음 상태 보고 후 새로고침하세요.',
  unsupported:'OPC UA 탐색에는 통합 게이트웨이 v1.13 이상이 필요합니다.'
}
const demo:Catalog={state:'ready',linked:{},tags:[
  {key:'a1'.repeat(32),path:'/PLC/냉각수/온도',kind:'Double'},
  {key:'b2'.repeat(32),path:'/PLC/냉각수/펌프 가동',kind:'Boolean'},
  {key:'c3'.repeat(32),path:'/PLC/전력/소비 전력',kind:'Float'}
]}
export function OpcUa({gid,api,trial=false}:Props){
  const [catalog,set]=useState<Catalog>()
  const [query,search]=useState('')
  const [selected,select]=useState<Record<string,Draft>>({})
  const [busy,wait]=useState(false)
  const [error,fail]=useState('')
  const [notice,show]=useState('')
  const url='/'+gid+'/opcua'
  const available=catalog?.tags.filter(t=>!catalog.linked[t.key])||[]
  const visible=catalog?.tags.filter(t=>(t.path+' '+t.kind+' '+t.key).toLowerCase().includes(query.toLowerCase()))||[]
  const chosen=available.filter(t=>selected[t.key])
  async function load(){
    wait(true);fail('')
    try{
      const data:Catalog=trial?demo:await api(url)
      set(data)
      select(old=>Object.fromEntries(data.tags.filter(t=>old[t.key]&&!data.linked[t.key]).map(t=>[t.key,old[t.key]])))
    }catch(e){fail((e as Error).message);set(undefined)}
    finally{wait(false)}
  }
  function toggle(tags:Tag[],on:boolean){
    const next={...selected}
    for(const t of tags){
      if(!on)delete next[t.key]
      else if(!catalog?.linked[t.key])next[t.key]??={
        point_id:'site.'+gid.replace(/-/g,'_')+'.ua.t'+t.key.slice(0,12),
        name:t.path.slice(1).slice(-80),unit:t.kind==='Boolean'?'bool':'count'}
    }
    select(next);show('')
  }
  async function submit(e:React.FormEvent<HTMLFormElement>){
    e.preventDefault()
    if(trial||!chosen.length||busy)return
    const interval_s=Number(new FormData(e.currentTarget).get('period'))
    const sensors=chosen.map(t=>({...selected[t.key],interval_s,source:'push',address:0,
      gateway_id:gid,edge:{driver:'opcua',ua_tag:t.key}}))
    wait(true);fail('');show('')
    try{
      await api(url,'POST',{sensors})
      select({});show(sensors.length+'개 등록 완료 · 다음 동기화 후 센서 관리에서 시험값을 확인하세요.')
      await load()
    }catch(e){fail((e as Error).message)}
    finally{wait(false)}
  }
  return <details className="autoRules" onToggle={e=>{if(e.currentTarget.open&&!busy)void load()}}>
    <summary>OPC UA 태그 탐색 · 센서 일괄 등록</summary>
    <div className="outputs">
      {trial&&<p>체험용 태그입니다. 선택과 설정을 연습할 수 있으며 실제 등록은 운영 서버에서 가능합니다.</p>}
      <button type="button" onClick={load} disabled={busy}>{busy?'처리 중…':'최근 보고 새로고침'}</button>
      {error&&<p role="alert">{error}</p>}
      {notice&&<p role="status">{notice}</p>}
      {catalog&&catalog.state!=='ready'&&<p>{messages[catalog.state]}</p>}
      {catalog?.state==='ready'&&<>
        <p>탐색 {catalog.tags.length}개 · 미등록 {available.length}개 · 선택 {chosen.length}개</p>
        {catalog.limited&&<p>탐색 범위에 도달했습니다. 일부 태그만 표시됩니다.</p>}
        {!catalog.tags.length&&<p>읽을 수 있는 숫자 또는 불리언 태그가 없습니다.</p>}
        <div className="outputLine">
          <input aria-label="태그 검색" placeholder="경로 또는 자료형 검색" value={query} onChange={e=>search(e.target.value)}/>
          <button disabled={busy} onClick={()=>toggle(visible,true)}>검색 결과 선택</button>
          <button disabled={busy} onClick={()=>select({})}>전체 해제</button>
        </div>
        <div className="scroll">{visible.map(t=><label key={t.key}>
          <input type="checkbox" disabled={busy||!!catalog.linked[t.key]} checked={!!selected[t.key]} onChange={e=>toggle([t],e.target.checked)}/>
          {' '+t.path+' · '+t.kind+' · '+t.key.slice(0,8)} {catalog.linked[t.key]&&'연결됨 '+catalog.linked[t.key]}
        </label>)}</div>
        {!!chosen.length&&<form onSubmit={submit}>
          <label>공통 수집 주기(초) <input type="number" min="1" max="3600" name="period" required defaultValue="60"/></label>
          <p>각 태그의 단위를 확인하세요. 등록한 센서는 시험 상태에서 수집을 시작합니다.</p>
          {chosen.map(t=>{
            const row=selected[t.key]
            function update(patch:Partial<Draft>){select({...selected,[t.key]:{...row,...patch}})}
            return <div key={t.key}><b>{t.path}</b>
              <div className="fields">
                <label>센서 이름<input required maxLength={80} value={row.name} onChange={e=>update({name:e.target.value})}/></label>
                <label>포인트 ID<input required maxLength={150} pattern="[a-z][a-z0-9_]*([.][a-z][a-z0-9_]*){3}" value={row.point_id} onChange={e=>update({point_id:e.target.value})}/></label>
                <label>단위<select value={row.unit} disabled={t.kind==='Boolean'} onChange={e=>update({unit:e.target.value})}>
                  {(t.kind==='Boolean'?['bool']:['count','degC','%','ppm','kW','kWh','m3','ug/m3']).map(u=><option key={u}>{u}</option>)}
                </select></label>
              </div></div>
          })}
          <button type="submit" disabled={busy||trial}>{chosen.length}개 시험 등록</button>
        </form>}
      </>}
    </div>
  </details>
}

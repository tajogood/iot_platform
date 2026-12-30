import * as React from 'react'
import {useEffect,useState} from 'react'

export type Candidate = {
  gateway:string,point:string,topic:string,path:string,seen:string,count:number
}
type Snapshot = {
  scan:{running:boolean,status:string,prefix:string,remaining:number}
  items:Candidate[]
}

export function Discovery({api,choose,disabled}:{
  api:(path:string,method?:string)=>Promise<any>
  choose:(item:Candidate)=>void
  disabled:boolean
}){
  const [open,expand]=useState(false)
  const [data,setData]=useState<Snapshot>()
  const [busy,setBusy]=useState(false)
  const [error,report]=useState('')
  const [version,reload]=useState(0)
  const [query,filter]=useState('')
  const base='sensors/discovery'
  useEffect(()=>{
    if(!open||busy)return
    let active=true
    let timer:number
    async function update(){
      try {
        const next:Snapshot=await api(base)
        if(!active)return
        setData(next)
        report('')
        timer=window.setTimeout(update,next.scan.running?2000:5000)
      } catch(e){
        if(active)report((e as Error).message)
      }
    }
    void update()
    return ()=>{active=false;window.clearTimeout(timer)}
  },[open,version,busy,api])
  async function scan(action:string){
    setBusy(true)
    try{
      const next=await api(base+'/'+action,'POST')
      setData(old=>old&&{...old,scan:next})
    }catch(e){report((e as Error).message)}
    finally{setBusy(false)}
  }
  const scanInfo=data?.scan
  const items=data?.items.filter(c=>[c.gateway,c.point,c.topic,c.path].join(' ').toLowerCase().includes(query.toLowerCase()))
  return <details open={open} onToggle={e=>expand(e.currentTarget.open)}
    className="sensorGuide" style={{padding:14,background:'#edf6f4',borderRadius:10}}>
    <summary style={{cursor:'pointer',fontWeight:700}}>미등록 센서 찾기</summary>
    <p>인증된 게이트웨이가 보낸 미등록 ID를 자동으로 표시합니다. 최근 15분 · 최대 300개 · 등록 전 측정값은 저장되지 않습니다.</p>
    {scanInfo&&<div style={{display:'flex',alignItems:'center',gap:10,flexWrap:'wrap'}}>
      {scanInfo.prefix?<><b>MQTT · {scanInfo.prefix}# · {scanInfo.status} {scanInfo.running&&scanInfo.remaining+'초'}</b>
        <button disabled={busy} onClick={()=>scan(scanInfo.running?'stop':'start')}>
          {scanInfo.running?'탐색 중지':'MQTT 60초 탐색'}</button></>:<span>외부 MQTT 미설정</span>}
      <button onClick={()=>reload(v=>v+1)}>후보 새로고침</button>
    </div>}
    {error&&<p role="alert">{error}</p>}
    {items&&<>
      <p>미등록 후보 {items.length}개 · 선택 후 이름, 단위와 주기를 확인하세요.</p>
      <input aria-label="후보 검색" placeholder="게이트웨이, 센서 ID, 토픽, 경로 검색" style={{width:'min(100%,360px)'}}
        value={query} onChange={e=>filter(e.target.value)}/>
      <div style={{maxHeight:330,overflow:'auto'}}>
        {items.map(c=><div key={JSON.stringify([c.gateway,c.point,c.topic,c.path])}
          style={{display:'flex',gap:12,flexWrap:'wrap',alignItems:'center',borderBottom:'1px solid #ceded9',padding:'12px 0'}}>
          <div style={{flex:'1 1 220px',overflowWrap:'anywhere'}}>
            <b>{c.point?c.gateway+' · '+c.point:c.topic+' → '+c.path}</b>
            <div>최근 감지 {new Date(c.seen).toLocaleTimeString('ko-KR')} · {c.count}회</div>
          </div>
          <button disabled={disabled||!!error} onClick={()=>{expand(false);choose(c)}}>등록 양식 열기</button>
        </div>)}
      </div>
    </>}
  </details>
}

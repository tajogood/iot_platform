import * as React from 'react'
import './deviceTree.css'

type Place={id:number,parent_id:number|null,name:string,depth:number,path:string}
type Asset={key:string,name:string,zone_id:number|null,revision:number,points:{point_id:string}[]}
type Layout={nodes:Place[],assets:Asset[]}
type Move={zone_id:number|null,assets:{key:string,revision:number}[]}
function status(p:Row){
  if(p.state!=='operating') return ({disabled:'중지',registered:'등록',testing:'시험',maintenance:'점검'} as Record<string,string>)[p.state]||'대기'
  if(!p.received_at||p.value==null)return '미수신'
  if(Date.now()-Date.parse(p.received_at)>Math.max(60,3*p.spec.interval_s)*1000)return '지연'
  const t=p.thresholds?.config
  return p.value>t?.upper?.trip||p.value<t?.lower?.trip?'기준 초과':'정상'
}
type Branch={key:string,label:string,kind:string,info?:string,state?:string,children:Branch[],gid?:string,pid?:string,path:string[]}
type Row=Record<string,any>
export function useDevices(layout:Layout|undefined, gateways:Row[], points:Row[]|undefined){
  const [scope,pick]=React.useState('')
  const [text,search]=React.useState('')
  const [closed,fold]=React.useState<Set<string>>(new Set())
  const [menu,show]=React.useState<string>()
  const [checked,check]=React.useState<Asset[]>([])
  const [batch,prepare]=React.useState<Asset[]>([])
  const [destination,target]=React.useState('')
  const [notice,notify]=React.useState('')
  const drag=React.useRef<{x:number,y:number,moving:boolean,over?:HTMLElement}|null>(null)
  const suppress=React.useRef(false)
  function stop(){
    drag.current?.over?.classList.remove('dtDrop')
    drag.current=null
  }
  function dropAt(e:React.PointerEvent){
    return document.elementFromPoint(e.clientX,e.clientY)?.closest<HTMLElement>('[data-zone]')
  }
  const dialog=React.useRef<HTMLDialogElement>(null)
  const assets=new Map(layout?.assets.map(a=>[a.key,a]))
  const chosen=new Set(checked.map(a=>a.key))
  const zonesList=layout?.nodes.filter(p=>p.depth===3)||[]
  const destinationName=zonesList.find(p=>String(p.id)===destination)?.path
  const zone_id=destination==='none'?null:Number(destination)
  const changes=batch.filter(a=>a.zone_id!==zone_id)
  function start(items:Asset[],zone=''){
    if(!items.length||!dialog.current)return
    prepare(items);target(zone);show(undefined);notify('')
    dialog.current.showModal()
  }
  const term=text.trim().toLowerCase()
  const all=new Map<string,Branch>()
  function add(parent:Branch|undefined,key:string,label:string,kind:string,info=''){
    const node:Branch={key,label,kind,info,children:[],path:parent?[...parent.path,label]:[]}
    parent?.children.push(node)
    all.set(key,node)
    return node
  }
  const root=add(undefined,'','전체 장비','전체')
  for(const p of [...layout?.nodes||[]].sort((a,b)=>a.depth-b.depth)){
    add(all.get('z'+p.parent_id)||root,'z'+p.id,p.name,['','고객사','사업장','구역'][p.depth])
  }
  const zones=new Map(layout?.assets.map(a=>[a.key,a.zone_id]))
  const parent=(key:string)=>all.get('z'+zones.get(key))||all.get('other')||add(root,'other',layout?'미배정':'위치 미확인','구역')
  function gateway(id:string,name:string,info:string){
    const k='gateway:'+id
    const g=add(parent(k),k,name,'게이트웨이',info)
    g.gid=id
    return g
  }
  for(const g of gateways){
    const n=gateway(g.gateway_id,g.name,[g.location,g.protocol,g.status].filter(Boolean).join(' '))
    n.state=g.status||(!g.enabled?'중지':undefined)
  }
  for(const p of points||[]){
    const id=p.spec.gateway_id||'gw-01'
    const direct=id==='_direct'||id==='_mqtt'
    const group=direct?parent('sensor:'+p.point_id):all.get('gateway:'+id)||gateway(id,id==='gw-01'?'기본 게이트웨이':id,id)
    const leaf=add(group,'sensor:'+p.point_id,p.name,direct?(id==='_mqtt'?'외부 MQTT':'직접 PUSH'):'센서',p.spec.topic||p.spec.source)
    leaf.pid=p.point_id
    leaf.state=group.state==='중지'?'중지':status(p)
  }
  if(layout&&!all.has('other'))add(root,'other','미배정','구역')
  const selected=all.get(scope)||root
  const hits=new Set<string>()
  function match(n:Branch,below:boolean):boolean{
    const found=below||!term||[n.label,n.info,n.state,n.kind,n.gid,n.pid].join(' ').toLowerCase().includes(term)
    let visible=found
    for(const child of n.children)if(match(child,found))visible=true
    if(visible||!n.key)hits.add(n.key)
    return visible
  }
  match(root,false)
  const ids=new Set<string>()
  function collect(n:Branch){
    if(!hits.has(n.key))return
    const id=points?n.pid:n.gid
    if(id)ids.add(id)
    n.children.forEach(collect)
  }
  collect(selected)
  function tree(choose:(node:Branch)=>void,busy:boolean,move:(body:Move)=>Promise<void>){
    function openNode(n:Branch){show(undefined);pick(n.key);choose(n)}
    const available=[...assets.values()].filter(a=>hits.has(a.key))
    function selectGroup(n:Branch){
      const items:Asset[]=[]
      function walk(b:Branch){
        const a=assets.get(b.key)
        if(a&&hits.has(b.key))items.push(a)
        b.children.forEach(walk)
      }
      walk(n);check(items);show(undefined)
    }
    async function apply(){
      dialog.current?.close()
      try{
        await move({zone_id,assets:changes.map(({key,revision})=>({key,revision}))})
        check([]);search('');fold(new Set());pick(zone_id===null?'other':'z'+zone_id)
        notify(changes.length+'개 배치 완료 · '+(destinationName||'미배정'))
      }catch(e){check([]);notify((e as Error).message)}
    }
    function row(n:Branch):React.ReactNode{
      const children=n.children.filter(c=>hits.has(c.key))
      const open=!!term||!closed.has(n.key)
      const toggle=()=>{const next=new Set(closed);if(open)next.add(n.key);else next.delete(n.key);fold(next)}
      const asset=assets.get(n.key)
      const zone=n.key==='other'?'none':n.kind==='구역'?n.key.slice(1):''
      const active=chosen.has(n.key)
      const state=n.state
      return <li key={n.key}>
        <div className="dtRow" data-active={selected===n} data-checked={active}
          data-zone={zone||undefined}
          onContextMenu={e=>{e.preventDefault();if(!busy)show(n.key)}}>

          {children.length&&!term?<button className="dtArrow" aria-label={n.label+(open?' 접기':' 펼치기')} aria-expanded={open} onClick={toggle}>{open?'▾':'▸'}</button>:<span/>}
          <button className="dtPick" disabled={busy} data-movable={!!asset}
            onPointerDown={e=>{
              suppress.current=false
              if(!asset||e.button!==0||e.pointerType==='touch')return
              drag.current={x:e.clientX,y:e.clientY,moving:false}
              e.currentTarget.setPointerCapture(e.pointerId)
            }}
            onPointerMove={e=>{
              const d=drag.current
              if(!asset||!d||!e.currentTarget.hasPointerCapture(e.pointerId))return
              if(!d.moving&&Math.hypot(e.clientX-d.x,e.clientY-d.y)<5)return
              d.moving=true
              d.over?.classList.remove('dtDrop')
              d.over=dropAt(e)||undefined
              d.over?.classList.add('dtDrop')
              const panel=e.currentTarget.closest('.dtNav')
              if(panel){
                const rect=panel.getBoundingClientRect()
                if(e.clientY<rect.top+24)panel.scrollTop-=12
                if(e.clientY>rect.bottom-24)panel.scrollTop+=12
              }
            }}
            onPointerUp={e=>{
              if(asset&&drag.current?.moving){
                suppress.current=true
                const zone=dropAt(e)?.dataset.zone
                if(zone&&!busy)start(active?checked:[asset],zone)
              }
              stop()
            }}
            onPointerCancel={stop} onLostPointerCapture={stop} title={[...n.path,n.gid||n.pid,n.info].filter(Boolean).join(' / ')}
            aria-current={selected===n?'true':undefined} onClick={e=>{if(suppress.current&&e.detail)return;if(!open)toggle();openNode(n)}}>
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
              <path d={n.pid?'M12 9a3 3 0 1 0 0 6 3 3 0 1 0 0-6 M6 6Q0 12 6 18M18 6Q24 12 18 18':n.gid?'M3 9h18v10H3zM6 9V3m12 6V3M6 14h3m2 0h3':'M2 6h8l2 3h10v11H2z'}/>
            </svg>
            <span>{n.label}<small>{n.gid||n.pid&&n.kind!=='센서'&&n.kind}</small></span>
            {state&&<strong className="dtState" data-level={['정상','연결됨'].includes(state)?'ok':['지연','미수신','기준 초과','중지'].includes(state)?'warn':'idle'}>{state}</strong>}
            {!!children.length&&<em>{children.length}</em>}
          </button>
          {asset?<input type="checkbox" aria-label={asset.name+' 이동 선택'} disabled={busy} checked={active}
            onChange={()=>check(active?checked.filter(a=>a.key!==asset.key):[...checked,asset])}/>:<span/>}
          <button disabled={busy} aria-label={n.label+' 작업'} aria-expanded={menu===n.key} onClick={()=>show(menu===n.key?undefined:n.key)}>⋯</button>
        </div>
        {menu===n.key&&<div className="dtActions">
          <button disabled={busy} onClick={()=>openNode(n)}>{n.pid?'센서 관리 열기':n.gid?'연결 정보 보기':'목록 보기'}</button>
          {asset?<button disabled={busy} onClick={()=>start(active?checked:[asset])}>구역 이동</button>:
            n.pid?<small>연결 게이트웨이와 함께 이동합니다.</small>:
            <button disabled={busy} onClick={()=>selectGroup(n)}>하위 장비 선택</button>}
          {zone&&!!checked.length&&<button disabled={busy} onClick={()=>start(checked,zone)}>여기로 이동</button>}
          <button onClick={()=>show(undefined)}>닫기</button>
        </div>}
        {open&&!!children.length&&<ul>{children.map(row)}</ul>}
      </li>
    }
    return <div className="dtNav" onKeyDown={e=>{if(e.key==="Escape")show(undefined)}} role="navigation" aria-label="장비 트리">
      <div className="dtTop"><b>장비 트리</b><button disabled={!!term} onClick={()=>fold(closed.size?new Set():new Set([...all.keys()].filter(Boolean)))}>{closed.size?'모두 펼치기':'모두 접기'}</button></div>
      <input type="search" aria-label={points?'센서 검색':'게이트웨이 검색'} placeholder="위치, 장비명, ID 검색" value={text} disabled={busy} onChange={e=>{search(e.target.value);openNode(root)}}/>
      {layout&&<div className="dtTools">
        <div>장비를 구역으로 끌거나 선택해 이동하세요.</div>
        <button disabled={busy||!available.length} onClick={()=>check(available)}>검색 결과 전체 선택</button>
        {!!checked.length&&<><button disabled={busy} onClick={()=>check([])}>해제</button>
          <button className="dtMove" disabled={busy} onClick={()=>start(checked)}>{checked.length}개 이동</button></>}
      </div>}
      {notice&&<p aria-live="polite">{notice}</p>}
      <ul>{row(root)}</ul>
      {points&&<small>조회 시점 기준 · 지연은 수신 간격이 설정 주기의 3배와 60초를 모두 넘은 경우입니다.</small>}
      <dialog className="dtDialog" ref={dialog} aria-label="장비 구역 이동">
        <b>장비 구역 이동 · {batch.length}개</b>
        <div className="dtList">{batch.map(a=><div key={a.key}>{a.name} · {a.key}<br/>{zonesList.find(p=>p.id===a.zone_id)?.path||'미배정'}{a.key.startsWith('gateway:')&&' · 연결 센서 '+a.points.length+'개'}</div>)}</div>
        <label>이동할 구역<select value={destination} onChange={e=>target(e.target.value)}>
          <option value="">목적지 선택</option>
          {zonesList.map(z=><option key={z.id} value={z.id}>{z.path}</option>)}
          <option value="none">미배정</option>
        </select></label>
        <p>게이트웨이의 연결 센서도 함께 이동합니다. 고객사를 변경하면 장비를 볼 수 있는 계정이 달라집니다.</p>
        {destination&&!changes.length&&<p>이미 같은 위치입니다.</p>}
        {changes.length>500&&<p>한 번에 500개까지 이동할 수 있습니다.</p>}
        <button onClick={()=>dialog.current?.close()}>취소</button>
        <button className="dtMove" disabled={busy||(!destinationName&&destination!=='none')||!changes.length||changes.length>500} onClick={apply}>이동 확정</button>
      </dialog>
      {!layout&&<p>배치 정보를 불러오지 못했습니다. 새로고침해 주세요.</p>}
    </div>
  }
  return {tree,ids,selected,reset:()=>{search('');pick('');fold(new Set())}}
}

import * as React from 'react'
import './deviceTree.css'

type Place={id:number,parent_id:number|null,name:string,depth:number}
type Layout={nodes:Place[],assets:{key:string,zone_id:number|null}[]}
type Branch={key:string,label:string,kind:string,info?:string,children:Branch[],gid?:string,pid?:string,path:string[]}
type Row=Record<string,any>
export function useDevices(layout:Layout|undefined, gateways:Row[], points:Row[]|undefined){
  const [scope,pick]=React.useState('')
  const [text,search]=React.useState('')
  const [closed,fold]=React.useState<Set<string>>(new Set())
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
  for(const g of gateways) gateway(g.gateway_id,g.name,[g.location,g.protocol,g.status].filter(Boolean).join(' '))
  for(const p of points||[]){
    const id=p.spec.gateway_id||'gw-01'
    const direct=id==='_direct'||id==='_mqtt'
    const group=direct?parent('sensor:'+p.point_id):all.get('gateway:'+id)||gateway(id,id==='gw-01'?'기본 게이트웨이':id,id)
    const leaf=add(group,'sensor:'+p.point_id,p.name,direct?(id==='_mqtt'?'외부 MQTT':'직접 PUSH'):'센서',p.spec.topic||p.spec.source)
    leaf.pid=p.point_id
  }
  const selected=all.get(scope)||root
  const hits=new Set<string>()
  function match(n:Branch,below:boolean):boolean{
    const found=below||!term||[n.label,n.info,n.kind,n.gid,n.pid].join(' ').toLowerCase().includes(term)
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
  function tree(choose:(node:Branch)=>void,busy:boolean){
    function row(n:Branch):React.ReactNode{
      const children=n.children.filter(c=>hits.has(c.key))
      const open=!!term||!closed.has(n.key)
      const toggle=()=>{const next=new Set(closed);if(open)next.add(n.key);else next.delete(n.key);fold(next)}
      return <li key={n.key}>
        <div className="dtRow" data-active={selected===n}>
          {children.length&&!term?<button className="dtArrow" aria-label={n.label+(open?' 접기':' 펼치기')} aria-expanded={open} onClick={toggle}>{open?'▾':'▸'}</button>:<span/>}
          <button className="dtPick" disabled={busy} title={[...n.path,n.gid||n.pid,n.info].filter(Boolean).join(' / ')}
            aria-current={selected===n?'true':undefined} onClick={()=>{pick(n.key);if(!open)toggle();choose(n)}}>
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
              <path d={n.pid?'M12 9a3 3 0 1 0 0 6 3 3 0 1 0 0-6 M6 6Q0 12 6 18M18 6Q24 12 18 18':n.gid?'M3 9h18v10H3zM6 9V3m12 6V3M6 14h3m2 0h3':'M2 6h8l2 3h10v11H2z'}/>
            </svg>
            <span>{n.label}<small>{n.gid||n.pid&&n.kind!=='센서'&&n.kind}</small></span>
            {!!children.length&&<em>{children.length}</em>}
          </button>
        </div>
        {open&&!!children.length&&<ul>{children.map(row)}</ul>}
      </li>
    }
    return <div className="dtNav" role="navigation" aria-label="장비 트리">
      <div className="dtTop"><b>장비 트리</b><button disabled={!!term} onClick={()=>fold(closed.size?new Set():new Set([...all.keys()].filter(Boolean)))}>{closed.size?'모두 펼치기':'모두 접기'}</button></div>
      <input type="search" aria-label={points?'센서 검색':'게이트웨이 검색'} placeholder="위치, 장비명, ID 검색" value={text} disabled={busy} onChange={e=>{search(e.target.value);pick('');choose(root)}}/>
      <ul>{row(root)}</ul>
      {!layout&&<p>배치 정보를 불러오지 못했습니다. 새로고침해 주세요.</p>}
    </div>
  }
  return {tree,ids,selected,reset:()=>{search('');pick('');fold(new Set())}}
}

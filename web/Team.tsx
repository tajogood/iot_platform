import * as React from 'react'
import {useState,useEffect} from 'react'
import './team.css'

const roles={admin:'관리자',operator:'운영자',viewer:'조회자'}
type Role=keyof typeof roles
type User={tenant_manager?:boolean,tenant_id?:number,actor:string,role:Role,enabled:boolean,facilities:number[]|null,can_control:boolean,version:string}
type TeamData={company?:import("./Tenants").Company,companies?:import("./Tenants").Company[],gateways?:{gateway_id:string,name:string}[],actor:string,members:User[],places:{id:number,name:string}[],events:{kind:string,actor:string,username:string,happened_at:string}[]}
type Output={channel:string,name:string,kind:string}
type Session={manager?:boolean,scoped:boolean,actor:string,role:Role,can_control:boolean,
  points:{point_id:string,name:string,facility:string,zone:string,value:number|null,unit:string,quality:string,ts:string}[],
  gateways:{gateway_id:string,name:string,facility:string,ready:boolean,outputs:Output[]}[]}

const when=(s:string)=>s?new Date(s).toLocaleString('ko-KR',{timeZone:'Asia/Seoul'}):'수신 대기'
export async function call(path:string,data?:object){
  const r=await fetch('/api/v1'+path,{headers:{'Content-Type':'application/json','X-Sensor-Console':'1'},method:data?'POST':'GET',
    body:JSON.stringify(data),cache:'no-store',signal:AbortSignal.timeout(10000)})
  const v=await r.json().catch(()=>null)
  if(!r.ok||!v)throw Error(typeof v?.detail==='string'?v.detail:r.status===422?'사용자 ID와 입력값을 확인하세요.':'로그인 상태와 권한을 확인하세요.')
  return v
}
export function Team({trial=false,tenant=false}:{trial?:boolean,tenant?:boolean}){
  const team=tenant?'/staff/team':'/manage/inventory/team'
  async function register(form:HTMLFormElement){
    const f=new FormData(form)
    lock(true);say('')
    try{
      const r=await call('/staff/sensors',{gateway_id:f.get('gid'),name:f.get('name'),unit:f.get('unit'),interval_s:Number(f.get('period'))})
      say('시험 등록 완료 · 센서 ID '+r.point_id);form.reset();await load()
    }catch(e){say((e as Error).message)}
    finally{lock(false)}
  }
  const [data,set]=useState<TeamData>()
  const [editing,edit]=useState<User|null>()
  const [role,choose]=useState<Role>('viewer')
  const [filter,search]=useState(''),[msg,say]=useState(''),[busy,lock]=useState(false)
  const [issued,show]=useState('')
  async function load(){set(await call(team))}
  useEffect(()=>{void load().catch(e=>say(e.message))},[])
  function open(u:User|null|undefined){edit(u);choose(u?.role??'viewer');show('');say('')}
  async function save(action:string,u?:User|null,form?:HTMLFormElement){
    const f=new FormData(form)
    const username=u?.actor||String(f.get('username')||'').trim()
    const selected=form?role:u!.role
    const places=selected==='admin'?[]:form?f.getAll('place').map(Number):u?.facilities||[]
    const control=selected==='operator'&&(form?f.has('control'):u!.can_control)
    if(action==='save'&&selected!=='admin'&&!places.length){say('사업장을 하나 이상 선택하세요.');return}
    const warning=action==='suspend'?'계정 정지':action==='renew'?'계정 활성화 및 키 재발급':
      selected==='admin'?'전체 사업장 관리 권한 부여':roles[selected]+' · 사업장 '+places.length+'곳'+(control?' · 장비 제어 허용':'')
    if((u||selected==='admin'||control)&&!confirm(username+' · '+warning+(u&&!trial?'\n기존 키는 즉시 만료됩니다.':'')+'\n계속할까요?'))return
    lock(true);say('');show('')
    try{
      const res=await call(team,{action,username,role:selected,facilities:places,can_control:control,version:u?.version})
      if(res.key)show(username+' · '+res.key)
      edit(undefined);say('저장했습니다.');await load()
    }catch(e){say((e as Error).message)}
    finally{lock(false)}
  }
  return <div className="team panel alerts">
    <div className="top"><b>사용자와 접근 권한</b><button value="new" disabled={!data||busy} onClick={()=>open(null)}>+ 사용자 추가</button></div>
    {trial&&<p>체험용 권한 설정입니다. 저장한 계정은 로그인하거나 실제 장비를 제어할 수 없습니다.</p>}
    <div className="teamRoles"><div><b>조회자</b>지정 사업장 센서 조회</div><div><b>운영자</b>조회와 점검 기록 · 제어 별도 허용</div>{!tenant&&<div><b>관리자</b>전체 사업장 · 장비 설정 및 계정 관리</div>}</div>
    <div role="status">{msg}</div>
    {data?.company&&<><h3>{data.company.name} · 센서 {data.company.sensors} / {data.company.sensor_limit??'무제한'}</h3>
      {data.gateways?.length?<form onSubmit={e=>{e.preventDefault();void register(e.currentTarget)}}>
        <div className="fields"><label>HTTP 게이트웨이<select name="gid">{data.gateways.map(g=><option key={g.gateway_id} value={g.gateway_id}>{g.name}</option>)}</select></label>
        <label>센서 이름<input name="name" required maxLength={60}/></label>
        <label>단위<select name="unit">{['degC','%','ppm','kW','kWh','bool','ug/m3','m3','count'].map(x=><option key={x}>{x}</option>)}</select></label>
        <label>수집 주기(초)<input name="period" type="number" min="1" max="3600" defaultValue={60} required/></label></div>
        <button disabled={busy}>센서 시험 등록</button></form>:<p>배정된 HTTP 게이트웨이가 없습니다.</p>}</>}
    {issued&&<div className="teamKey">접속 키는 한 번만 표시됩니다. 로그인 시 사용자 ID와 키를 입력하세요.<code>{issued}</code><button onClick={()=>show('')}>닫기</button></div>}
    {data&&editing!==undefined&&<form key={editing?.actor||'new'} onSubmit={e=>{e.preventDefault();void save('save',editing,e.currentTarget)}}>
      <div className="fields">
        <label>사용자 ID<input required name="username" pattern={String.raw`[a-zA-Z0-9_.\-]{1,50}`} maxLength={50} readOnly={!!editing} defaultValue={editing?.actor} placeholder="영문, 숫자, 점, 밑줄, 하이픈"/></label>
        <label>역할<select value={role} onChange={e=>choose(e.target.value as Role)}>{Object.entries(roles).filter(([k])=>!tenant||k!=='admin').map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
      </div>
      {role==='admin'?<p>모든 사업장과 미배정 장비에 접근할 수 있습니다.</p>:<fieldset><legend>접근 사업장</legend>
        {!data.places.length&&'사업장 관리에서 사업장을 먼저 등록하세요.'}
        {data.places.map(p=><label key={p.id}><input type="checkbox" name="place" value={p.id} defaultChecked={editing?.facilities?.includes(p.id)}/>{p.name}</label>)}
      </fieldset>}
      {role==='operator'&&<label><input type="checkbox" name="control" defaultChecked={editing?.can_control}/>장비 수동 제어 허용 · 지정 사업장 내 HTTP 게이트웨이</label>}
      <div className="alert-tools"><button value="save" disabled={busy}>{trial?'권한 저장':'저장 및 키 발급'}</button>
      <button type="button" disabled={busy} onClick={()=>open(undefined)}>취소</button></div>
    </form>}
    {data&&<>
      <div className="alert-tools"><input aria-label="사용자 검색" type="search" placeholder="사용자 ID 검색" value={filter} onChange={e=>search(e.target.value)}/>
        <small>활성 {data.members.filter(u=>u.enabled).length}명 · 정지 {data.members.filter(u=>!u.enabled).length}명</small>
        <button disabled={busy} onClick={()=>{edit(undefined);say('');void load().catch(e=>say(e.message))}}>새로고침</button></div>
      {!data.members.length&&<p>등록된 개별 계정이 없습니다.</p>}
      {data.members.filter(u=>u.actor.toLowerCase().includes(filter.trim().toLowerCase())).map(u=><div className="teamRow" key={u.actor}>
        <div><b>{u.actor}</b> · {u.tenant_manager?'고객사 관리자':roles[u.role]} · {u.enabled?'활성':'정지'}
          <div>{u.tenant_manager?data.companies?.find(c=>c.id===u.tenant_id)?.name:u.facilities===null?(u.role==='admin'?'전체 사업장':'기존 전체 접근 계정'):data.places.filter(p=>u.facilities!.includes(p.id)).map(p=>p.name).join(', ')||'배정 없음'}
          {u.role!=='admin'&&(u.can_control?' · 수동 제어 허용':' · 제어 불가')}</div></div>
        {u.actor===data.actor?<small>로그인 중</small>:<div>
          {!u.tenant_manager&&<button disabled={busy} onClick={()=>open(u)}>권한 수정</button>}
          {(!trial||!u.enabled)&&<button disabled={busy} onClick={()=>void save('renew',u)}>{u.enabled?'키 재발급':'다시 활성화'}</button>}
          {u.enabled&&<button disabled={busy} onClick={()=>void save('suspend',u)}>정지</button>}
        </div>}
      </div>)}
      <h3>최근 권한 변경</h3>
      {data.events.map((e,i)=><p key={i}>{when(e.happened_at)} · {e.username} · {e.kind} · 작업자 {e.actor}</p>)}
    </>}
  </div>
}

export function SessionGate({children}:{children:React.ReactNode}){
  const [s,set]=useState<Session>(),[fail,error]=useState(''),[msg,say]=useState(''),[busy,lock]=useState(false)
  useEffect(()=>{
    let live=true,timer:number
    async function load(){
      try{
        const next=await call('/staff/session')
        if(live){set(next);if(next.scoped)timer=window.setTimeout(load,10000)}
      }catch(e){if(live){set(undefined);error((e as Error).message)}}
    }
    void load()
    return ()=>{live=false;clearTimeout(timer)}
  },[])
  async function write(path:string,data:object){
    lock(true);say('')
    try{await call('/staff/'+path,data);say(path==='notes'?'점검 기록을 저장했습니다.':'명령을 접수했습니다. 장비 응답 전에는 실행을 보장하지 않습니다.')}
    catch(e){say((e as Error).message)}
    finally{lock(false)}
  }
  if(!s)return <div className="panel">{fail||'접근 권한 확인 중…'}{fail&&<button onClick={()=>location.reload()}>다시 로그인</button>}</div>
  if(!s.scoped)return <>{children}</>
  return <div className="team panel alerts"><div className="top"><b>LARIX · 사업장 현황</b>{s.actor} · {s.manager?'고객사 관리자':roles[s.role]}</div>{s.manager&&<Team tenant/>}
    <p>배정된 사업장의 최근 측정값 · 10초마다 갱신</p><div role="status">{msg}</div>
    {!s.points.length&&<p>배정된 센서가 없습니다.</p>}
    {s.points.map(p=><div key={p.point_id} className="teamRow">
      <div><b>{p.facility} / {p.zone} · {p.name}</b><small> · {p.point_id}</small><div>{p.value??'—'} {p.unit} · {when(p.ts)} {p.quality&&p.quality!=='good'?'· 품질 확인':''}</div></div>
      {s.role==='operator'&&<button disabled={busy} onClick={()=>{const note=prompt(p.name+' 점검 내용')?.trim();if(note)void write('notes',{point_id:p.point_id,note})}}>점검 기록</button>}
    </div>)}
    {s.can_control&&<><h3>장비 제어</h3><p>수동 명령을 접수하면 해당 채널의 자동제어가 중지됩니다.</p>
      {s.gateways.map(g=><div className="teamRow" key={g.gateway_id}><b>{g.facility} · {g.name} {g.ready?'':' · 연결 대기'}</b>
        {g.outputs.map(o=><div key={o.channel}>{o.name} · {o.channel} {[true,false].map(desired=>{
          const action=desired?'켜기':'끄기'
          return <button key={action} disabled={!g.ready||busy} onClick={()=>{
            const reason=prompt(g.name+' · '+o.name+' '+action+' 사유')?.trim()
            if(reason&&confirm(g.facility+' / '+g.name+' / '+o.name+' · '+action+' 명령을 전송할까요?'))void write('commands/'+g.gateway_id,{channel:o.channel,kind:o.kind,name:o.name,desired,reason,command_id:crypto.randomUUID()})
          }}>{action}</button>
        })}</div>)}</div>)}
    </>}
  </div>
}

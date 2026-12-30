'use strict'
const el=id=>document.getElementById(id)
const time=t=>t?new Date(t).toLocaleString('ko-KR',{timeZone:'Asia/Seoul',hour12:false}):'—'
const quality={good:'정상',stale:'지연',comm_error:'통신 오류',out_of_range:'범위 초과'}
const states={registered:'등록 대기',testing:'시험 중',maintenance:'점검 중',disabled:'사용 중지',operating:'운영'}
const unit=u=>u==='degC'?'°C':u
let auth=null, selected='', timer, generation=0, loaded=null
function node(tag,text){
  const n=document.createElement(tag)
  n.textContent=text
  return n
}
function choices(id,title,pairs){
  const select=el(id),prior=select.value
  select.replaceChildren(new Option(title,''))
  for(const [key,name] of new Map(pairs))select.add(new Option(name,String(key)))
  select.value=prior
  if(select.selectedIndex<0)select.selectedIndex=0
}
function clear(){
  closeEditor()
  loaded=null
  for(const id of ['cards','history','facility','zone','heading','since','customer','stamp','total'])el(id).replaceChildren()
  el('dashboard').hidden=true
  el('detail').hidden=true
}
function logout(msg=''){
  generation++
  clearTimeout(timer)
  auth=null
  selected=''
  clear()
  el('login').reset()
  el('login').hidden=false
  el('login').querySelector('button').disabled=false
  el('logout').hidden=true
  el('error').textContent=msg
}
function render(data){
  loaded=data
  el('login').hidden=true
  el('logout').hidden=false
  el('dashboard').hidden=false
  el('customer').textContent=data.customer
  el('stamp').textContent=time(data.now)+' 기준 · 한국 시간 · 10초마다 갱신 · 센서 읽기 전용'
  choices('facility','전체 사업장',data.points.map(p=>[p.facility_id,p.facility]))
  const points=data.points.filter(p=>!el('facility').value||String(p.facility_id)===el('facility').value)
  choices('zone','전체 구역',points.map(p=>[p.zone_id,p.facility+' / '+p.zone]))
  const prefs=data.dashboard
  const hidden=new Set(prefs.hidden)
  el('cards').classList.toggle('compact',prefs.compact)
  if(draft && (draft.revision!==prefs.revision || draft.ids!==identity(data.points))){
    closeEditor()
    el('error').textContent='설정이나 장비 배정이 변경되어 최신 목록을 불러왔습니다.'
  }
  const rows=ordered(points,prefs.order).filter(p=>!hidden.has(p.point_id)).filter(p=>!el('zone').value||String(p.zone_id)===el('zone').value)
  el('total').textContent=rows.length?'센서 '+rows.length+'개':data.points.length?'표시할 센서가 없습니다. 필터나 카드 설정을 확인하세요.':'배정된 센서가 없습니다.'
  el('cards').replaceChildren()
  for(const p of rows){
    const button=document.createElement('button')
    button.setAttribute('aria-pressed',String(p.point_id===selected))
    button.append(node('small',p.facility+' / '+p.zone),node('b',p.name),
      node('strong',p.value==null?'—':p.value+' '+unit(p.unit)))
    const late=p.ts && Date.parse(data.now)-Date.parse(p.ts)>Math.max(15,3*p.period)*1000
    const status=!p.ts?'수신 대기':late?'수신 지연':quality[p.quality]
    const line=node('span',states[p.state]+' · '+status+' · '+time(p.ts))
    if(status!=='정상')line.className='warn'
    button.append(line)
    button.onclick=()=>{selected=p.point_id;el('detail').hidden=true;refresh(true)}
    el('cards').append(button)
  }
  const current=rows.find(p=>p.point_id===selected)
  el('detail').hidden=!current||data.selected!==selected
  el('history').replaceChildren()
  if(!el('detail').hidden){
    el('heading').textContent=current.name+' · 최근 60건'
    el('since').textContent=time(current.visible_from)+' 이후 측정·수신한 기록'
    for(const r of data.history){
      const tr=document.createElement('tr')
      for(const v of [time(r.ts),r.value==null?'—':r.value+' '+unit(current.unit),quality[r.quality],time(r.received_at)])tr.append(node('td',v))
      el('history').append(tr)
    }
    if(!data.history.length)el('since').textContent+=' · 수신 내역 없음'
  }
}
async function refresh(scroll=false){
  if(!auth)return
  clearTimeout(timer)
  const seq=++generation
  try{
    const r=await fetch('/api/v1/customer/overview'+(selected?'?point_id='+encodeURIComponent(selected):''),
      {headers:auth,credentials:'omit',cache:'no-store',signal:AbortSignal.timeout(8000)})
    if(seq!==generation)return
    if(r.status===404&&selected){selected='';clear();return refresh()}
    if(!r.ok)return logout(r.status===401?'고객 계정 ID와 접속 키를 확인하세요.':'조회할 수 없습니다. 관리자에게 문의하세요.')
    const data=await r.json()
    if(seq!==generation)return
    el('error').textContent=''
    render(data)
    if(scroll)el('detail').scrollIntoView({block:'nearest'})
    timer=setTimeout(refresh,10000)
  }catch{
    if(seq===generation)logout('서버에 연결하지 못했습니다. 다시 로그인하세요.')
  }
}
el('login').onsubmit=e=>{
  e.preventDefault()
  const form=new FormData(e.currentTarget)
  auth={'X-Customer-ID':form.get('username').trim(),'X-Customer-Key':form.get('secret').trim()}
  el('login').reset()
  el('login').querySelector('button').disabled=true
  refresh()
}
el('logout').onclick=()=>logout()
el('reload').onclick=()=>refresh()
for(const id of ['zone','facility','close']){
  el(id)[id==='close'?'onclick':'onchange']=()=>{
    selected=''
    if(id==='facility')el('zone').value=''
    if(loaded)render(loaded)
    refresh()
  }
}
window.addEventListener('pagehide',()=>logout())

let draft=null
const identity=points=>JSON.stringify(points.map(p=>p.point_id).sort())
function ordered(points,order){
  const rank=new Map(order.map((pid,i)=>[pid,i]))
  return [...points].sort((a,b)=>(rank.get(a.point_id)??order.length)-(rank.get(b.point_id)??order.length))
}
function closeEditor(){
  draft=null
  el('editor').hidden=true
  el('edit').hidden=false
  el('ordering').replaceChildren()
  el('feedback').textContent=''
}
function drawEditor(){
  el('ordering').replaceChildren()
  draft.points.forEach((p,i)=>{
    const row=node('div',''), label=node('label',''), box=document.createElement('input')
    box.type='checkbox'
    box.checked=!draft.hidden.has(p.point_id)
    box.onchange=()=>box.checked?draft.hidden.delete(p.point_id):draft.hidden.add(p.point_id)
    label.append(box,' '+p.name,node('small',p.facility+' / '+p.zone))
    row.append(label)
    for(const step of [-1,1]){
      const j=i+step,button=node('button',step<0?'↑':'↓')
      button.setAttribute('aria-label',p.name+(step<0?' 위로':' 아래로'))
      button.disabled=j<0||j>=draft.points.length
      button.onclick=()=>{
        draft.points.splice(j,0,...draft.points.splice(i,1))
        drawEditor()
        el('ordering').children[j].scrollIntoView({block:'nearest'})
      }
      row.append(button)
    }
    el('ordering').append(row)
  })
}
function edit(reset){
  const prefs=loaded.dashboard
  draft={revision:prefs.revision,ids:identity(loaded.points),points:ordered(loaded.points,reset?[]:prefs.order),
         hidden:new Set(reset?[]:prefs.hidden)}
  el('compact').checked=!reset&&prefs.compact
  el('edit').hidden=true
  el('editor').hidden=false
  el('save').disabled=false
  drawEditor()
}
el('edit').onclick=()=>edit(false)
el('reset').onclick=()=>edit(true)
el('cancel').onclick=closeEditor
el('save').onclick=async()=>{
  const session=auth,current=draft
  el('save').disabled=true
  el('editor').inert=true
  try{
    const r=await fetch('/api/v1/customer/dashboard',{method:'PUT',credentials:'omit',
      headers:{...auth,'Content-Type':'application/json'},signal:AbortSignal.timeout(8000),
      body:JSON.stringify({revision:draft.revision,order:draft.points.map(p=>p.point_id),
        hidden:[...draft.hidden],compact:el('compact').checked})})
    if(auth!==session)return
    if(r.status===401)return logout('다시 로그인하세요.')
    if(r.ok){
      closeEditor()
      selected=''
      return refresh()
    }
    if(r.status===409||r.status===422){
      await refresh()
      if(auth===session)el('error').textContent='설정이나 배정이 변경되었습니다. 최신 목록에서 다시 편집하세요.'
    }else throw Error()
  }catch{
    if(current===draft)el('feedback').textContent='저장을 확인할 수 없습니다. 새로고침 후 다시 시도하세요.'
  }finally{
    el('editor').inert=false
    el('save').disabled=false
  }
}

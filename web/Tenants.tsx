import * as React from 'react'
import {useState,useEffect} from 'react'
import {call} from './Team'
export type Company={id:number,name:string,enabled:boolean,sensor_limit:number|null,history_days:number|null,version:string|null,sensors:number,facilities:number,members:number}
export function Tenants({trial=false}:{trial?:boolean}){
  const [list,set]=useState<Company[]>([]),[msg,say]=useState(''),[key,show]=useState(''),[busy,lock]=useState(false)
  const path='/manage/inventory/tenants'
  async function load(){set(await call(path))}
  useEffect(()=>{void load().catch(e=>say(e.message))},[])
  async function save(c:Company,form:HTMLFormElement,manager=false){
    const data=new FormData(form),enabled=data.has('enabled')
    if(!manager&&enabled!==c.enabled&&!confirm(c.name+' 고객사 접근을 '+(enabled?'재개':'중지')+'할까요?'))return
    lock(true);show('');say('')
    try{
      if(manager){
        const username=String(data.get('username')).trim()
        const r=await call('/manage/inventory/team',{username,action:'save',role:'viewer',facilities:[],can_control:false,manager_for:c.id})
        if(r.key)show(username+' · '+r.key)
        form.reset()
      }else await call(path,{customer_id:c.id,version:c.version,enabled,sensor_limit:Number(data.get('limit')),history_days:Number(data.get('days'))})
      say(c.name+' · 저장했습니다.');await load()
    }catch(e){say((e as Error).message)}
    finally{lock(false);window.scrollTo(0,0)}
  }
  return <div className="team panel alerts">
    <div className="top"><b>고객사 운영 현황</b><button disabled={busy} onClick={()=>load().catch(e=>say(e.message))}>새로고침</button></div>
    <div className="teamRoles"><div><b>고객사 {list.length}곳</b>이용 중 {list.filter(c=>c.enabled).length}곳</div>
      <div><b>배정 센서 {list.reduce((n,c)=>n+c.sensors,0)}개</b>시험 및 중지 센서 포함</div>
      <div><b>소속 계정 {list.reduce((n,c)=>n+c.members,0)}개</b>활성 계정 기준</div></div>
    <p>고객사와 사업장 등록은 사업장 관리에서 진행하세요. 이용 중지는 고객 접근을 차단하며 수집과 기존 자동제어는 유지됩니다. 조회 기간은 원본을 삭제하지 않습니다.</p>
    {trial&&<p>체험판에서는 설정만 저장합니다. 실제 로그인 키는 발급되지 않습니다.</p>}
    <div role="status">{msg}</div>
    {key&&<div className="teamKey">한 번만 표시되는 관리자 접속 키<code>{key}</code><button onClick={()=>show('')}>닫기</button></div>}
    {list.map(c=><div key={c.id+'-'+c.version}>
      <div className="teamRow"><b>{c.name} · {c.enabled?'이용 중':'중지'}</b>
        <div>사업장 {c.facilities}곳 · 계정 {c.members}개 · 센서 {c.sensors} / {c.sensor_limit??'무제한'} · 조회 {c.history_days?c.history_days+'일':'기간 제한 없음'}</div></div>
      <form onSubmit={e=>{e.preventDefault();void save(c,e.currentTarget)}}>
        <div className="fields">
          <label>센서 등록 한도<input name="limit" type="number" required min={c.sensors} max="1000000" defaultValue={c.sensor_limit??''}/></label>
          <label>조회 기간(일)<input name="days" type="number" required min="1" max="3650" defaultValue={c.history_days??''}/></label>
        </div>
        <div className="alert-tools"><label><input type="checkbox" name="enabled" defaultChecked={c.enabled}/>고객사 이용 허용</label>
          <button value="save" disabled={busy}>정책 저장</button></div>
      </form>
      {c.enabled&&<form className="alert-tools" onSubmit={e=>{e.preventDefault();void save(c,e.currentTarget,true)}}>
        <label>고객사 관리자 ID <input name="username" required maxLength={50}/></label>
        <button disabled={busy}>고객사 관리자 추가</button></form>}
    </div>)}
  </div>
}

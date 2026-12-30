import { Automation, type AutomationData } from './Automation'
import * as React from 'react'
import {useEffect,useState} from 'react'

type Output={channel:string,name:string,kind:string}
type Entry={command_id:string,label:string,channel:string,desired:boolean,actual:boolean|null,
  created_at:string,status:string,actor:string,reason:string,note:string,claimed_at:string|null}
type Snapshot=AutomationData&{ready:boolean,outputs:Output[],history:Entry[]}
const kinds:Record<string,string>={lamp:'조명',pump:'펌프',fan:'팬',relay:'릴레이'}
const statuses:Record<string,string>={queued:'전달 대기',sent:'응답 대기',success:'성공',failed:'실패',cancelled:'취소'}
const active=(r:Entry)=>['queued','sent'].includes(r.status)
const state=(v:boolean|null)=>v===null?'미확인':v?'켜짐':'꺼짐'

export function Controls({gid,api}:{gid:string,api:(path:string,method?:string,body?:unknown)=>Promise<any>}){
  const path='/'+gid+'/commands'
  const [data,show]=useState<Snapshot>()
  const [busy,lock]=useState(false)
  const [error,fail]=useState('')
  const [draft,select]=useState<{output:Output,desired:boolean,id:string}>()
  useEffect(()=>{
    if(busy)return
    let live=true
    async function refresh(){
      try{
        const result=await api(path)
        if(live)show(result)
      }catch(e){if(live){show(undefined);fail((e as Error).message)}}
    }
    void refresh()
    const timer=setInterval(()=>{if(!document.hidden)void refresh()},3000)
    return ()=>{live=false;clearInterval(timer)}
  },[busy,api])
  async function change(suffix:string,body?:unknown){
    lock(true);fail('')
    try{
      await api(path+suffix,'POST',body)
      select(undefined)
      show(await api(path))
    }catch(e){fail((e as Error).message+' · 재요청 전 이력을 확인하세요.')}
    finally{lock(false)}
  }
  return <div className="outputs">
    <div className="sensorHead"><b>원격 제어 · {gid}</b>
      <span className={data?.ready?'online':''}>{!data?'조회 중':data.ready?'제어 연결됨':'제어 연결 대기'}</span>
    </div>
    <div className="meta">게이트웨이가 알린 출력만 표시합니다. 30초 내 응답이 없으면 현장 상태를 확인하세요.</div>
    {error&&<div role="alert">{error}</div>}
    {data&&!data.outputs.length&&<code>제어 채널 등록 · POST /api/v1/gateways/{gid}/commands/poll</code>}
    {data?.outputs.map(o=>{
      const pending=data.history.some(h=>h.channel===o.channel&&active(h))
      return <div key={o.channel} className="outputLine">
        <div><b>{o.name}</b> · {kinds[o.kind]} · {o.channel}</div>
        {pending?'처리 중':[true,false].map(v=><button key={String(v)}
          disabled={busy||!data.ready||!!draft}
          onClick={()=>{fail('');select({output:o,desired:v,id:crypto.randomUUID()})}}>{v?'켜기':'끄기'}</button>)}
      </div>
    })}
    {draft&&<form onSubmit={e=>{
      e.preventDefault()
      const reason=String(new FormData(e.currentTarget).get('reason')).trim()
      if(!reason)return fail('제어 사유를 입력하세요.')
      void change('',{...draft.output,desired:draft.desired,command_id:draft.id,reason})
    }}>
      <b>{draft.output.name} · {draft.output.channel} · {draft.desired?'켜기':'끄기'}</b>
      <label>제어 사유<input name="reason" required maxLength={160}/></label>
      <button disabled={busy||!data?.ready} value="save">명령 전송 확정</button>
      <button type="button" disabled={busy} onClick={()=>select(undefined)}>돌아가기</button>
    </form>}
    {data&&<Automation saveGraph={async (body,version)=>{
      await api(path+'/rules'+(version?'/'+version:''),version?'PUT':'POST',body)
      void api(path).then(show).catch(e=>fail(e.message))
    }} preview={body=>api(path+"/rules/preview","POST",body)} data={data} busy={busy} change={change}/>}
    <h4>제어 이력 · 최근 100건</h4>
    <div className="scroll"><table><thead><tr>
      {['요청 시각','대상','요청','결과','장비 보고','작업자','사유 · 응답'].map(h=><th key={h}>{h}</th>)}
    </tr></thead><tbody>
      {data?.history.map(h=><tr key={h.command_id}>
        <td>{new Date(h.created_at).toLocaleString('ko-KR')}</td>
        <td>{h.label} · {h.channel}</td><td>{state(h.desired)}</td>
        <td>{statuses[h.status]||(h.claimed_at?'응답 시간 초과':'전달 만료')}
          {h.status==='queued'&&<button disabled={busy} onClick={()=>void change('/'+h.command_id+'/cancel')}>전달 취소</button>}</td>
        <td>{state(h.actual)}</td><td>{h.actor}</td><td>{h.reason} {h.note}</td>
      </tr>)}
    </tbody></table></div>
    {data&&!data.history.length&&<div className="meta">제어 이력이 없습니다.</div>}
  </div>
}

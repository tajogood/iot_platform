import * as React from 'react'
import {useEffect,useState} from 'react'

const titles={agent_modbus:'Modbus 장기 대기',agent_restart:'반복 재시작',agent_offline:'상태 보고 중단'}
const labels={open:'진행 중',automatic:'자동 복구 확인',cleared:'경보 해제',excluded:'감시 종료',unknown:'이전 기록'}
type Event={id:number,code:keyof typeof titles,opened_at:string,recovered_at:string|null,seconds:number,
  outcome:keyof typeof labels,reason:string|null,occurrences:number}
type History={now:string,summary:{total:number,ongoing:number,automatic:number,mean_s:number|null},items:Event[]}
type Props={gid:string,trial?:boolean,api:(path:string)=>Promise<History>}
function duration(seconds:number|null){
  if(seconds===null)return '—'
  const units=[Math.floor(seconds/86400),Math.floor(seconds/3600)%24,Math.floor(seconds/60)%60,seconds%60]
  return units.map((v,i)=>v?v+['일','시간','분','초'][i]:'').filter(Boolean).slice(0,2).join(' ')||'0초'
}
const stamp=(v:string)=>new Date(v).toLocaleString('ko-KR',{timeZone:'Asia/Seoul',hour12:false})
function example(days:number):History{
  const now=Date.now(),ago=(s:number)=>new Date(now-s*1000).toISOString()
  const items:Event[]=[
    {id:3,code:'agent_offline',opened_at:ago(330),recovered_at:null,seconds:330,outcome:'open',reason:null,occurrences:days===1?1:2},
    {id:2,code:'agent_modbus',opened_at:ago(5600),recovered_at:ago(5297),seconds:303,outcome:'automatic',reason:'장기 대기 해제 및 Modbus 재시도 측정값 확인',occurrences:1}
  ]
  if(days>1)items.push({id:1,code:'agent_offline',opened_at:ago(90000),recovered_at:ago(89880),seconds:120,
    outcome:'cleared',reason:'상태 보고 재개 · 자동 복구 근거 부족',occurrences:2})
  return {now:ago(0),summary:{total:items.length,ongoing:1,automatic:1,mean_s:303},items}
}

export function Incidents({gid,api,trial=false}:Props){
  const [open,toggle]=useState(false)
  const [days,period]=useState(7)
  const [tick,refresh]=useState(0)
  const [data,set]=useState<History>()
  const [error,fail]=useState('')
  const [filter,choose]=useState('all')
  const latest=React.useRef(api)
  latest.current=api
  useEffect(()=>{
    if(!open)return
    let active=true,timer:number
    async function poll(){
      try{
        const next=trial?example(days):await latest.current('/'+gid+'/incidents?days='+days)
        if(active){set(next);fail('')}
      }catch(e){if(active)fail((e as Error).message)}
      if(active&&!trial)timer=window.setTimeout(poll,30000)
    }
    void poll()
    return ()=>{active=false;window.clearTimeout(timer)}
  },[open,days,gid,tick,trial])
  const rows=data?.items.filter(i=>filter==='all'||(filter==='repeat'?i.occurrences>1:i.outcome===filter))||[]
  return <details className="autoRules" onToggle={e=>toggle(e.currentTarget.open)}>
    <summary>장애 이력 · 자동 복구</summary>
    <div className="outputs">
      {trial&&<p>체험용 예시입니다. 실제 장애와 복구 기록은 운영 서버에서 확인하세요.</p>}
      <div className="choices">
        <label>조회 기간　<select value={days} onChange={e=>{period(Number(e.target.value));set(undefined);fail('')}}>
          {[1,7,30].map(d=><option key={d} value={d}>최근 {d}일</option>)}
        </select></label>
        <label>표시 조건　<select value={filter} onChange={e=>choose(e.target.value)}>
          <option value="all">전체 이력</option><option value="repeat">동일 유형 반복</option>
          {Object.entries(labels).map(([v,k])=><option key={v} value={v}>{k}</option>)}
        </select></label>
        <button onClick={()=>refresh(t=>t+1)}>새로고침</button>
      </div>
      {error&&<p role="alert">{error} {data&&'· 이전 조회 결과입니다.'}</p>}
      {!data&&!error&&<p>장애 이력 조회 중…</p>}
      {data&&<>
        <div className="fields">
          <div className="autoRule">진행 중<br/><b>{data.summary.ongoing}건</b></div>
          <div className="autoRule">자동 복구 확인<br/><b>{data.summary.automatic}건</b></div>
          <div className="autoRule">자동 복구 평균 소요<br/><b>{duration(data.summary.mean_s)}</b></div>
        </div>
        <p className="meta">{stamp(data.now)} 기준 · 한국 시간{!trial&&' · 30초마다 갱신'}<br/>
          기간 중 발생한 장애와 이전부터 진행 중인 장애 {data.summary.total}건입니다. 반복 횟수는 기간 내 같은 유형의 발생 건수입니다.</p>
        {data.summary.total>data.items.length&&<p>진행 중인 건을 우선해 최근 200건 내에서 필터링합니다. 요약은 전체 기준입니다.</p>}
        {!rows.length&&<p>조건에 맞는 장애가 없습니다.</p>}
        <div className="scroll">{rows.map(i=><div key={i.id} className="outputLine">
          <div><b>{titles[i.code]}</b>{i.occurrences>1&&' · 기간 내 '+i.occurrences+'회'}
            <div className="meta">{stamp(i.opened_at)} → {i.recovered_at?stamp(i.recovered_at):'현재'}</div>
            {i.reason||(i.outcome==='unknown'?'복구 판정 도입 전 기록입니다.':
              i.code==='agent_modbus'?'회선 전원과 배선을 확인하세요.':i.code==='agent_restart'?'서비스 로그와 종료 원인을 확인하세요.':'게이트웨이 전원과 서버 연결을 확인하세요.')}
          </div>
          <div><b style={{color:i.outcome==='open'?'#a32b17':i.outcome==='automatic'?'#096851':'inherit'}}>{labels[i.outcome]}</b>
            <br/>{duration(i.seconds)} {i.outcome==='open'?'경과':'소요'}</div>
        </div>)}</div>
        <small>시간은 중앙에서 장애를 감지한 시점부터 계산합니다. 자동 재시도 성공 근거가 있는 건만 평균에 포함합니다. 경보 해제와 담당자의 처리 종료는 별도로 관리됩니다.</small>
      </>}
    </div>
  </details>
}

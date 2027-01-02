import {LinkSettings,LinkRecord,type Catalog,type LinkHistory} from './LinkSettings'
import {Probe,ProbeSummary,type SensorProbe} from './Probe'
import {version} from './agentPackages'
import * as React from 'react'
import {useEffect,useState} from 'react'
type Recovery={managed:boolean,restarts:number,last_exit:string,waiting:number,isolated:number,restored:number,reconnections:number}
type Health={ha_peer?:string,recovery?:Recovery,catalog?:Catalog,can_probe?:boolean,typed_modbus?:boolean,rtu?:boolean,links?:Record<string,string>,integrated?:boolean,inputs?:number,errors?:number,ota?:boolean,update_error?:string,version?:string,system?:string,release?:string,arch?:string,cpu:number|null,memory:number|null,free:number,total:number,uptime:number,period:number,boot:string,can_restart:boolean,events:[number,string][]}
type Job={expires?:string,diagnostic?:SensorProbe|LinkHistory,target?:string,id:string,action:string,status:string,actor:string,reason:string,period:number,previous:number,created:string,finished:string|null}
type Data={paired?:boolean,sensors?:SensorProbe[],target?:string,report?:{health?:Health,stale:boolean,received_at:string},jobs:Job[],trial?:boolean,logs?:{kind:string,happened_at:string}[]}
const events:Record<string,string>={started:'프로그램 시작',online:'통신 연결',offline:'통신 단절',configured:'설정 적용',settings_error:'설정 적용 오류'}
const stages:Record<string,string>={failed:'실패',pending:'장비 확인 대기',expired:'확인 시간 초과',applied:'적용 확인',cancelled:'취소'}
const when=(t:string|number)=>new Date(t).toLocaleString('ko-KR',{timeZone:'Asia/Seoul'})
const gb=(n:number)=>(n/1073741824).toFixed(1)
const example:Recovery={managed:true,restarts:1,last_exit:'collector',waiting:2,isolated:1,restored:3,reconnections:2}
const causes:Record<string,string>={collector:'수집 루프 정지',sender:'전송 루프 정지',exit:'프로세스 종료'}
function RecoveryPanel({info,trial,stale}:{info:Recovery,trial?:boolean,stale?:boolean}){
  return <div className="sensorGuide">
    <b>자동 복구 상태{trial?' · 예시':stale?' · 마지막 보고 기준':''}</b>
    <p>{info.managed?'수집 90초 또는 전송 180초 동안 루프가 멈추면 서비스가 재시작합니다.':'자동 재시작 미사용 · 서비스로 실행하세요.'}</p>
    <div className="teamRoles">
      <div>중앙 재연결<b>{info.reconnections}회</b></div>
      <div>Modbus 재시도 대기<b>{info.waiting}대</b></div>
      <div>Modbus 통신 복구<b>{info.restored}회</b></div>
    </div>
    {info.isolated>0&&<p role="alert">장기 재시도 대상 {info.isolated}대 · 6회 연속 실패 후 최소 5분 간격으로 연결을 확인합니다. 전원과 배선을 확인하세요.</p>}
    <div className="meta">시작 직전 연속 재시작 {info.restarts}회{info.last_exit&&' · '+causes[info.last_exit]} · 통신 횟수는 이번 실행 기준</div>
  </div>
}
export function Remote({gid,api}:{gid:string,api:(path:string,method?:string,body?:unknown)=>Promise<Data>}){
  const [data,set]=useState<Data>(),[error,fail]=useState(''),[note,say]=useState(''),[busy,lock]=useState(false),[tick,refresh]=useState(0)
  const path='/'+gid+'/remote'
  useEffect(()=>{
    let live=true,timer:number
    async function load(){
      try{const d=await api(path);if(live){set(d);fail('')}}
      catch(e){if(live)fail((e as Error).message)}
      if(live)timer=window.setTimeout(load,5000)
    }
    void load()
    return ()=>{live=false;clearTimeout(timer)}
  },[gid,tick])
  const h=data?.report?.health
  const disabled=busy||!!error||!h||data?.report?.stale||data?.jobs.some(j=>j.status==='pending')
  async function change(link:string,after:string){
    const catalog=h?.catalog
    if(!h||!catalog||disabled)return
    const reason=prompt(gid+' · '+(link||'기본 장비')+' · '+catalog.rows[link].current+' → '+after+'\n시험 후 적용할 변경 사유를 입력하세요 (최대 120자)')?.trim()
    if(!reason)return
    if(reason.length>120){say('사유는 120자 이하로 입력하세요.');return}
    lock(true);say('')
    try{
      await api(path,'POST',{action:'link',period:h.period,previous:h.period,boot:h.boot,
        change:{link,after,revision:catalog.revision},reason})
      say('통신 설정 요청 접수 · 아래 작업 이력에서 적용 결과를 확인하세요.')
      refresh(t=>t+1)
    }catch(e){say((e as Error).message)}
    finally{lock(false)}
  }
  async function probe(s:SensorProbe,reason:string){
    if(!h?.can_probe||disabled)return
    lock(true);say('')
    try{
      await api(path,'POST',{action:'probe',period:h.period,previous:h.period,boot:h.boot,
        point_id:s.point_id,revision:s.revision,reason})
      say('진단 요청 접수 · 아래 이력에서 결과를 확인하세요. 요청은 150초 후 만료됩니다.')
      refresh(t=>t+1)
    }catch(e){say((e as Error).message)}
    finally{lock(false)}
  }
  async function submit(period:number,restart=false,target?:string){
    if(!h||disabled)return
    const reason=prompt('작업 사유를 입력하세요 (최대 120자)')?.trim()
    if(!reason)return
    if(reason.length>120){say('사유는 120자 이하로 입력하세요.');return}
    if(!confirm(gid+' · '+(target?'v'+target+'로 업데이트합니다. 수집이 잠시 중단됩니다.':restart?'프로그램을 재시작합니다. 수집이 잠시 중단될 수 있습니다.':'상태 보고 주기를 '+period+'초로 변경합니다.')+' 계속할까요?'))return
    lock(true);say('')
    try{await api(path,'POST',{target,action:target?'update':restart?'restart':'configure',period,previous:h.period,boot:h.boot,reason})
      say('요청 접수 · 다음 상태 보고에서 전달합니다. 적용 결과는 작업 이력을 확인하세요.');refresh(t=>t+1)
    }catch(e){say((e as Error).message)}
    finally{lock(false)}
  }
  return <div className="outputs">
    <div className="top"><b>원격 관리 · {gid}</b><small>5초마다 조회</small></div>
    {error&&<p role="alert">{error}</p>}
    {!data&&!error&&'보고 조회 중…'}
    {data?.trial&&<p>체험판은 실제 장비에 연결되지 않습니다. 등록된 장비의 작업 기록을 확인할 수 있습니다.</p>}
    {gid!=='gw-01'&&(data?.trial||h?.recovery)&&<RecoveryPanel info={data?.trial?example:h!.recovery!} trial={data?.trial} stale={data?.report?.stale}/>}
    {data?.paired&&<p>이중화 사용 중 · 개별 통신 진단과 원격 연결 변경은 이중화를 해제한 뒤 사용할 수 있습니다.</p>}
    {!data?.paired&&gid!=='gw-01'&&(data?.trial||h?.can_probe)&&<Probe sensors={data?.sensors||[]} disabled={!!disabled} trial={data?.trial} send={probe}/>}
    {!data?.paired&&gid!=='gw-01'&&(data?.trial||h?.integrated)&&<LinkSettings key={h?.catalog?.revision} catalog={h?.catalog}
      sensors={data?.sensors||[]} trial={data?.trial} disabled={!!disabled} send={change}/>}
    {h?.integrated&&!h.can_probe&&<p>원격 통신 진단은 통합 에이전트 v1.8 이상에서 지원합니다.</p>}
    {data&&!data.trial&&!h&&<p>장비 상태 보고 대기 · 수집기 또는 HTTP 전송 프로그램을 연결하면 자원 사용량과 설정이 표시됩니다.</p>}
    {h&&<><div className="meta">마지막 보고 {when(data!.report!.received_at)} · {data?.report?.stale?'보고 지연':'통신 정상'} · 실행 {Math.floor(h.uptime/60)}분</div>
      <div className="meta"><b>{gid==='gw-01'?'MQTT 수집기':h.integrated?'통합 에이전트':'HTTP 전송기'} · {h.version?'v'+h.version:'버전 미보고'}</b>　{[h.system,h.release,h.arch].filter(Boolean).join(' · ')}
        {gid!=='gw-01'&&h.version&&<div>{h.version===version?'배포 버전과 일치':'배포 버전 v'+version+'과 다름 · 상단 다운로드에서 확인하세요.'}</div>}
      </div>
      {h.integrated&&(h.version==='1.5.0'||h.typed_modbus)&&!h.rtu&&<p>RTU 비활성 · 수집기 실행 환경에 pyserial 3.5를 설치한 뒤 수집기를 다시 시작하세요.</p>}
      {h.integrated&&<p>Modbus 형식 · {h.typed_modbus?'16·32비트 정수 및 FLOAT32':'기본 UINT16 · 확장 형식은 v1.6 이상 필요'}</p>}
      {h.links&&<details><summary>추가 현장 장비 · {Object.keys(h.links).length}대</summary>
        {Object.entries(h.links).map(([id,driver])=><div key={id}>{id} · {driver==='modbus'?'Modbus TCP':driver==='rtu'?'Modbus RTU · RS-485':'BACnet/IP'}</div>)}
        <p>현장 콘솔에서 관리합니다. 원격 변경을 허용한 TCP 장비의 주소가 중앙에 보고됩니다.</p></details>}
      {h.integrated&&<div className="outputLine"><div>배정 센서 {h.inputs}개 · 수집 오류 {h.errors}개<br/>
        {h.ota?(data?.target?'서명 패키지 있음':'배포 대기 중인 새 버전 없음'):'원격 업데이트 미설정'} {h.update_error}</div>
        {data?.target&&<button disabled={disabled} onClick={()=>void submit(h.period,false,data.target)}>v{data.target} 업데이트</button>}
      </div>}
      <div className="teamRoles"><div>CPU<b>{h.cpu==null?'측정 대기':h.cpu+'%'}</b></div><div>메모리<b>{h.memory==null?'미지원':h.memory+'%'}</b></div>
      <div>디스크 여유<b>{gb(h.free)} / {gb(h.total)} GiB</b></div></div>
      <div className="alert-tools">상태 보고 주기 · {h.ha_peer?'이중화 10초 / 해제 후 ':'현재 '}{h.period}초
        {[10,30,60].map(n=><button key={n} disabled={disabled||n===h.period} onClick={()=>void submit(n)}>{n}초</button>)}
        <button disabled={disabled||!h.can_restart} onClick={()=>void submit(h.period,true)}>프로그램 재시작</button>
      </div>
      <p>센서 수집 주기는 유지됩니다. {h.can_restart?'':'재시작은 현장에서 허용해야 합니다.'}</p>
    </>}
    <div role="status">{note}</div>
    <b>최근 장비 이벤트</b>
    {h?.events.slice().reverse().map(([t,e],i)=><div className="meta" key={i}>{when(t*1000)} · {events[e]||e}</div>)}
    {data?.logs?.map((l,i)=><div key={i}>{when(l.happened_at)} · {l.kind}</div>)}
    {!h?.events.length&&!data?.logs?.length&&<p>수신된 이벤트가 없습니다.</p>}
    <b>원격 작업 이력 · 이전 설정 복원</b>
    {data?.jobs.map(j=><div className="outputLine" key={j.id}>
      <div>{when(j.created)} · {j.actor} · {j.action==='link'?'통신 설정':j.action==='probe'?'통신 진단':j.action==='update'?'업데이트 v'+j.target:j.action==='restart'?'재시작':j.previous+'초 → '+j.period+'초'} · {j.action==='probe'&&j.status==='applied'?'진단 완료':stages[j.status]}<br/>{j.diagnostic&&('before' in j.diagnostic?<LinkRecord entry={j.diagnostic}/>:<ProbeSummary sensor={j.diagnostic}/>)}{j.reason} {j.finished&&when(j.finished)}{j.status==='pending'&&j.expires&&' · 만료 '+when(j.expires)}</div>
      {!data?.paired&&j.status==='applied'&&j.diagnostic&&'before' in j.diagnostic&&h?.catalog&&j.diagnostic.applied_revision===h.catalog.revision&&
        <button disabled={disabled} onClick={()=>{const d=j.diagnostic as LinkHistory;void change(d.link,d.before)}}>이전 통신 설정 복원</button>}
      {j.action==='configure' &&j.status==='applied'&&<button disabled={disabled||h?.period===j.previous} onClick={()=>void submit(j.previous)}>{j.previous}초로 복원</button>}
    </div>)}
    {!data?.jobs.length&&<p>작업 이력이 없습니다.</p>}
  </div>
}

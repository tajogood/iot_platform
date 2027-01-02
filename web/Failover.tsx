import * as React from 'react'
type Check={sensors:number,issues:string[]}
type Device={gid:string,check?:Check,name:string,peer?:string,tcp?:string[],enabled:boolean,fresh:boolean}
type Pair={check:Check&{target:string},first_good_at?:string,first_good_point?:string,main_id:string,spare_id:string,holder:string,desired?:string,remaining:number,generation:string,switches:number,switched?:string,confirmed:boolean}
type Event={actor:string,happened_at:string,kind:string,detail:{main_id?:string,spare_id?:string,reason?:string,previous?:string,current?:string,mode?:string}}
type State={devices:Device[],pairs:Pair[],events:Event[]}
const example:State={
  devices:[{gid:'gw-02',name:'1동 주 장비',peer:'gw-03',enabled:true,fresh:false},{gid:'gw-03',name:'1동 대기 장비',peer:'gw-02',enabled:true,fresh:true}],
  pairs:[{main_id:'gw-02',spare_id:'gw-03',holder:'gw-03',remaining:36,generation:'demo',switches:1,confirmed:true,first_good_point:'room.a.env.temp',first_good_at:'2027-01-02T01:00:00Z',check:{sensors:12,target:'gw-02',issues:['gw-02 · 최근 25초 내 상태 보고 없음']}}],
  events:[{actor:'system',happened_at:'',kind:'수집 장비 전환',detail:{previous:'gw-02',current:'gw-03',mode:'automatic'}}]
}
const action:Record<string,string>={create:'이중화 등록',switch:'수집 장비 전환',remove:'이중화 해제'}
export function Failover({api,trial=false}:{api:(path:string,method?:string,body?:unknown)=>Promise<State>,trial?:boolean}){
  const [data,set]=React.useState<State|undefined>(trial?example:undefined)
  const [open,toggle]=React.useState(false),[main,choose]=React.useState('')
  const [busy,lock]=React.useState(false),[error,fail]=React.useState(''),[message,say]=React.useState('')
  const [tick,refresh]=React.useState(0)
  React.useEffect(()=>{
    if(!open||trial)return
    let live=true,timer:number
    async function read(){
      try{const state=await api('/ha');if(live){set(state);fail('')}}
      catch(e){if(live)fail((e as Error).message)}
      if(live)timer=window.setTimeout(read,5000)
    }
    void read()
    return ()=>{live=false;clearTimeout(timer)}
  },[open,tick,trial])
  const device=(gid:string)=>data?.devices.find(d=>d.gid===gid)
  const available=data?.devices.filter(d=>!data.pairs.some(p=>[p.main_id,p.spare_id].includes(d.gid)))||[]
  const primary=available.find(d=>d.gid===main)
  const spare=available.find(d=>d.gid===primary?.peer)
  const ready=primary?.check&&spare&&primary.check.issues.length===0
  async function submit(op:string,main_id:string,spare_id:string,generation?:string){
    if(trial||busy||error)return
    const reason=prompt(action[op]+' · '+main_id+' / '+spare_id+'\n작업 사유를 입력하세요. 전환 중 수집이 잠시 중단됩니다.')?.trim()
    if(!reason)return
    if(reason.length>120){say('사유는 120자 이하로 입력하세요.');return}
    lock(true);say('')
    try{
      await api('/ha','POST',{op,main_id,spare_id,generation,reason})
      say(action[op]+' 요청을 처리했습니다. 최신 상태를 확인하세요.');choose('');refresh(t=>t+1)
    }catch(e){say((e as Error).message)}finally{lock(false)}
  }
  const disabled=trial||busy||!!error
  return <details className="autoRules" onToggle={e=>toggle(e.currentTarget.open)}>
    <summary>게이트웨이 이중화 · 자동 전환</summary>
    <div className="outputs">
      <b>Modbus TCP · 주 장비와 대기 장비</b>
      {trial&&<p>체험 예시 · 주 장비의 보고가 끊겨 대기 장비가 수집을 맡은 상태입니다. 실제 전환은 실행되지 않습니다.</p>}
      <p>두 PC에 v1.12 이상을 설치하고 현장 콘솔에서 상대 ID를 서로 지정하세요. 같은 장비 ID가 같은 TCP 대상에 연결되는지 확인하세요. 센서는 주 장비에만 배정합니다.</p>
      <p>인계 점검은 등록 설정과 최근 보고를 비교합니다. 실제 장비와의 통신은 전환 후 첫 정상 수신으로 확인하세요.</p>
      <p>보고 간격 10초 · 중앙 연결이 끊기면 30초 후 수집을 멈춥니다. 대기 장비는 기존 권한이 만료된 뒤 다음 보고에서 수집을 시작합니다. 주 장비 복귀 후에는 직접 전환하세요.</p>
      {error&&<p role="alert">{error}</p>}
      <div role="status">{message}</div>
      {data?.pairs.map(p=>{
        const next=p.holder===p.main_id?p.spare_id:p.main_id
        return <div className="autoRule" key={p.main_id}>
          <div className="simulation"><b>{p.desired?'전환 대기 → '+p.desired:!p.remaining?'권한 만료 · 다음 보고 대기':!p.confirmed?'주 장비 확인 대기':'수집 권한 · '+p.holder}</b>
            <div>권한 만료까지 {p.remaining}초 · 전환 {p.switches}회 {p.switched&&' · 최근 '+new Date(p.switched).toLocaleString('ko-KR')}</div>
          </div>
          <div className="teamRoles">
            <div>인계 대상 센서<b>{p.check.sensors}개</b></div>
            <div>다음 장비 · {p.check.target}<b style={{color:p.check.issues.length?'#a32b17':'#075e53'}}>{p.check.issues.length?'점검 필요':'설정 일치'}</b></div>
            <div>현재 권한 · 첫 정상 수신<b>{!p.remaining?'권한 만료':p.first_good_at?'수신 확인':'확인 대기'}</b></div>
          </div>
          {p.remaining>0&&p.first_good_at&&<div className="meta">{p.first_good_point} · {new Date(p.first_good_at).toLocaleString('ko-KR',{timeZone:'Asia/Seoul'})} KST · 첫 정상값 기준</div>}
          {p.check.issues.map(reason=><div role="alert" key={reason}>{reason}</div>)}
          {[p.main_id,p.spare_id].map((gid,i)=>{
            const d=device(gid)
            return <div key={gid} className="outputLine"><div>{i?'대기':'주'} · {d?.name} ({gid})</div>
              <b>{!d?.enabled?'수신 중지':!d.fresh?'보고 지연':d.peer!==(i?p.main_id:p.spare_id)?'상대 ID 확인':'보고 정상'}</b></div>
          })}
          <div className="alert-tools">
            <button disabled={disabled||!!p.desired||!!p.check.issues.length||!device(next)?.fresh} onClick={()=>submit('switch',p.main_id,p.spare_id,p.generation)}>{next}로 전환</button>
            <button disabled={disabled||(p.remaining>0&&p.holder!==p.main_id)} onClick={()=>submit('remove',p.main_id,p.spare_id,p.generation)}>이중화 해제</button>
          </div>
        </div>
      })}
      {!trial&&data&&<div className="autoRule">
        <label>주 게이트웨이　<select value={primary?main:''} onChange={e=>choose(e.target.value)}>
          <option value="">주 장비를 선택하세요</option>{available.map(d=><option key={d.gid} value={d.gid}>{d.name} ({d.gid})</option>)}
        </select></label>
        {primary&&<p>대기 장비 · {spare?.name||'미지정'} {primary.peer}　{ready?'상호 지정 확인 · 인계 센서 '+primary.check?.sensors+'개':!primary.check?'두 장비의 상대 ID와 최근 보고를 확인하세요.':''}</p>}
        {primary?.check?.issues.map(reason=><div role="alert" key={reason}>{reason}</div>)}
        <button disabled={disabled||!ready} onClick={()=>spare&&submit('create',main,spare.gid)}>이중화 등록</button>
      </div>}
      <b>최근 이중화 이력</b>
      {data?.events.map(({detail:d,actor,happened_at,kind},i)=><div className="meta" key={i}>
        {happened_at&&new Date(happened_at).toLocaleString('ko-KR')} · {actor} · {d.mode==='automatic'?'자동 전환':d.mode==='manual'?'수동 전환':kind} · {d.previous?d.previous+' → '+d.current:d.main_id+' / '+d.spare_id} {d.reason}
      </div>)}
      {!data?.events.length&&<p>이력이 없습니다.</p>}
    </div>
  </details>
}

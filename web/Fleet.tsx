import * as React from 'react'
import {version} from './agentPackages'
type Group={name:string,members:string[],revision:number}
type Item={gid:string,status:string,message?:string,previous?:number,version?:string}
type Run={id:string,name:string,actor:string,reason:string,created:string,action:string,target:string,state:string,items:Item[],parent?:string}
type Data={groups:Group[],runs:Run[],version:string}
type Props={rows:{gateway_id:string,name:string,enabled:boolean,protocol:string}[],visible:string[],trial?:boolean,
  api:(path:string,method?:string,body?:unknown)=>Promise<Data>}
const labels:Record<string,string>={queued:'순서 대기',pending:'장비 확인 중',applied:'적용 완료',skipped:'건너뜀',failed:'실패',cancelled:'취소',
 running:'진행 중',paused:'일시정지',stopping:'중단 대기',stopped:'중단됨',finished:'종료',pause:'일시정지',resume:'계속 진행',stop:'남은 배포 중단',retry:'실패 장비만 재시도'}
const active=(r:Run)=>['running','paused','stopping'].includes(r.state)
const empty:Group={name:'',members:[],revision:0}
const sample:Run={id:'example',name:'사업장 A',actor:'예시',reason:'수집기 점검',created:'',state:'finished',action:'configure',target:'30',
 items:[{gid:'gw-02',status:'applied',previous:60},{gid:'gw-03',status:'failed',message:'최근 장비 보고 없음'},{gid:'gw-04',status:'skipped',message:'이미 적용됨'}]}

export function Fleet(props:Props){
  const [open,toggle]=React.useState(false)
  return <details className="autoRules" onToggle={e=>toggle(e.currentTarget.open)}>
    <summary>게이트웨이 그룹 · 순차 배포</summary>
    {open&&<Manager {...props}/>}
  </details>
}

function Manager({rows,visible,trial,api}:Props){
  const [data,set]=React.useState<Data>({groups:[],runs:trial?[sample]:[],version})
  const [group,edit]=React.useState<Group>(empty),[target,choose]=React.useState('30')
  const [busy,lock]=React.useState(false),[error,fail]=React.useState(''),[note,say]=React.useState('')
  const request=React.useRef(0)
  const devices=rows.filter(r=>r.protocol==='HTTP PUSH')
  const running=data.runs.some(active)
  const saved=data.groups.find(g=>g.name===group.name&&g.revision===group.revision&&g.members.join()===group.members.join())
  const update=target==='update'
  const title=update?'에이전트 v'+data.version:'보고 주기 '+target+'초'
  async function load(){
    const id=++request.current
    try{const result=await api('/fleet');if(id===request.current){set(result);fail('')}}
    catch(e){if(id===request.current)fail((e as Error).message)}
  }
  React.useEffect(()=>{
    if(trial)return
    void load()
    const timer=window.setInterval(()=>void load(),5000)
    return ()=>{window.clearInterval(timer);request.current++}
  },[trial])
  async function execute(path:string,body:object){
    if(busy)return
    lock(true);say('');fail('')
    try{
      if(trial){
        const g={...group,name:group.name.trim(),revision:group.revision+1}
        set({...data,groups:[...data.groups.filter(v=>v.name!==g.name),g]})
        edit(g);say('이 화면을 닫을 때까지 그룹을 미리 볼 수 있습니다.')
      }else{
        await api('/fleet/'+path,'POST',body)
        if(path==='groups')edit({...group,name:group.name.trim(),revision:group.revision+1})
        say(path==='groups'?'그룹을 저장했습니다.':'요청을 접수했습니다. 아래에서 진행 상황을 확인하세요.')
        await load()
      }
    }catch(e){fail((e as Error).message)}
    finally{lock(false)}
  }
  function start(){
    if(!saved||trial)return
    const reason=prompt(group.name+' · '+group.members.length+'대 · '+title+' 순차 배포 사유 (최대 120자)')?.trim()
    if(reason&&reason.length>120){fail('사유는 120자 이하로 입력하세요.');return}
    if(reason)void execute('runs',{name:group.name,revision:group.revision,action:update?'update':'configure',target:update?data.version:target,reason})
  }
  function control(r:Run,op:string){
    const reason=prompt(r.name+' · '+labels[op]+' 사유 (최대 120자)')?.trim()
    if(reason&&reason.length>120){fail('사유는 120자 이하로 입력하세요.');return}
    if(reason)void execute('runs/'+r.id,{op,reason})
  }
  return <div className="outputs">
    {trial&&<p>체험판 · 그룹을 구성하고 배포 순서를 미리 볼 수 있습니다. 아래 작업 이력은 예시이며 장비에 요청을 보내지 않습니다.</p>}
    <b>1. 배포 그룹 구성</b>
    <div className="fields">
      <label>그룹 선택<select disabled={busy} value={group.revision?group.name:''} onChange={e=>edit(data.groups.find(g=>g.name===e.target.value)||empty)}>
        <option value="">새 그룹</option>{data.groups.map(g=><option key={g.name} value={g.name}>{g.name} ({g.members.length}대)</option>)}
      </select></label>
      <label>그룹 이름<input maxLength={60} disabled={busy||!!group.revision} placeholder="예시) 1공장" value={group.name} onChange={e=>edit({...group,name:e.target.value})}/></label>
    </div>
    <div className="alert-tools">
      <button disabled={busy} onClick={()=>edit({...group,members:devices.filter(d=>visible.includes(d.gateway_id)).map(d=>d.gateway_id)})}>현재 트리 범위 선택</button>
      <button disabled={busy} onClick={()=>edit({...group,members:[]})}>모두 해제</button>
      <b>{group.members.length} / 100대</b>
    </div>
    <div className="scroll choices">
      {devices.map(d=>{
        const id=d.gateway_id,index=group.members.indexOf(id)
        return <label key={id}><input type="checkbox" disabled={busy} checked={index>=0}
          onChange={()=>edit({...group,members:index>=0?group.members.filter(g=>g!==id):[...group.members,id]})}/>
          {index>=0?(index+1)+'. ':''}{d.name} ({id}) {d.enabled?'':'· 수신 중지'}</label>
      })}
      {!devices.length&&<p>HTTP PUSH 게이트웨이를 먼저 등록하세요.</p>}
    </div>
    <button disabled={busy||!!saved||!group.members.length||group.members.length>100||!group.name.trim()} onClick={()=>void execute('groups',{...group,name:group.name.trim()})}>그룹 저장</button>
    <div className="outputLine" style={{marginTop:16}}>
      <b>2. 순차 배포</b>
      <select aria-label="배포 항목" value={target} onChange={e=>choose(e.target.value)}>
        {['10','30','60'].map(n=><option key={n} value={n}>상태 보고 주기 {n}초</option>)}
        <option value="update">서명된 업데이트 v{data.version}</option>
      </select>
      <button disabled={trial||busy||running||!saved||!!error} onClick={start}>배포 시작</button>
    </div>
    <div className="simulation">{title} · {group.members.join(' → ')||'장비를 선택하세요.'}</div>
    <p>{!saved?'그룹을 저장한 후 시작하세요. ':''}선택 순서대로 한 대씩 처리합니다. {update?'재시작 중 수집이 중단될 수 있습니다. 실패 시 남은 배포가 일시정지됩니다.':'센서 측정 주기는 유지됩니다.'} 일시정지와 중단은 다음 장비부터 적용됩니다.</p>
    {error&&<p role="alert">{error}</p>}<div role="status">{note}</div>
    <b>배포 이력 {trial?'· 예시':'· 5초마다 갱신'}</b>
    {!data.runs.length&&<p>배포 이력이 없습니다.</p>}
    {data.runs.map((r,i)=>{
      const count=(s:string)=>r.items.filter(t=>t.status===s).length
      const done=r.items.length-count('pending')-count('queued')
      const actions=r.state==='running'?['pause','stop']:r.state==='paused'?['resume','stop']:!active(r)&&count('failed')?['retry']:[]
      return <details className="autoRule" key={r.id} open={i===0}>
        <summary>{r.name} · {r.action==='update'?'v'+r.target:r.target+'초'} {r.parent?'재시도':''} · {labels[r.state]} · 처리 {done}/{r.items.length} · 실패 {count('failed')}</summary>
        <progress style={{width:'100%',accentColor:'#067765'}} value={done} max={r.items.length}/>
        <div>{r.created&&new Date(r.created).toLocaleString('ko-KR')} · {r.actor} · {r.reason}</div>
        <div className="scroll">{r.items.map(t=><div className="outputLine" key={t.gid}><div>{t.gid} {r.action==='update'?t.version:t.previous?t.previous+'초':''}</div>
          <b style={{color:t.status==='failed'?'#a32b17':'#075e53'}}>{labels[t.status]}</b>{t.message}</div>)}</div>
        <div className="alert-tools">{actions.map(op=><button disabled={trial||busy||(op==='retry'&&running)} key={op} onClick={()=>control(r,op)}>{labels[op]}</button>)}</div>
      </details>
    })}
  </div>
}

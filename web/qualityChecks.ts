export type Limits={low:number|null,high:number|null,jump:number|null,flat:number|null,peer:string|null,delta:number|null}
export type Reading={received_at?:string,ts:string,value:number|null,quality:string}
export type Point={point_id:string,name:string,state:string,revision:number,version:number,unit:string,gateway:string,
  driver?:string|null,link?:string|null,period:number,since:string,enabled:boolean|null,low?:number,high?:number,jump?:number,config?:Limits,samples:Reading[]}
export const defaults=(p:Point):Limits=>({low:p.low??(p.unit==='%'?0:null),high:p.high??(p.unit==='%'?100:null),
  jump:p.jump??null,flat:['bool','count','kWh','m3'].includes(p.unit)?null:12,peer:null,delta:null})
const fmt=(n:number)=>Number(n.toPrecision(6))
const age=(now:number,s:Reading)=> (now-Date.parse(s.ts))/1000
const late=(p:Point)=>Math.max(15,3*p.period)
function usable(s:Reading|undefined):s is Reading & {value:number}{
  return !!s&&s.quality==='good'&&Number.isFinite(s.value)
}
function inside(p:Point,v:number){
  const c=p.config??defaults(p)
  return (c.low==null||v>=c.low)&&(c.high==null||v<=c.high)
}
export function inspect(p:Point,points:Map<string,Point>,now:number){
  const issues:{kind:string,reason:string,tip:string}[]=[]
  const add=(kind:string,reason:string,tip:string)=>issues.push({kind,reason,tip})
  if(p.state!=='operating')return {status:'제외',issues,info:({registered:'등록 대기',testing:'시험 중',maintenance:'점검 중',disabled:'사용 중지'} as Record<string,string>)[p.state]||p.state}
  const c=p.config??defaults(p),[a,b]=p.samples
  const delay=a?age(now,a):(now-Date.parse(p.since))/1000
  let info=''
  const lag=latency(a)
  if(p.enabled!==false&&lag!=null&&lag>delayLimit(p)&&delay>=-5)
    add('전송 지연',fmt(lag)+'초 경과 · 기준 '+delayLimit(p)+'초','측정 시각과 서버 도착 시각의 차이입니다. 전송 대기열과 장비 시계를 확인하세요.')
  if(p.enabled===false)add('수집 중지',p.gateway+' 중지 상태','게이트웨이 설정을 확인하세요.')
  else if(delay>late(p)&&a&&a.received_at&&now-Date.parse(a.received_at)<=late(p)*1000&&lag!=null&&lag>delayLimit(p))
    info='과거 측정값 도착 · 최신값 대기'
  else if(delay>late(p))add('결측',Math.floor(delay)+'초간 새 측정 없음 · 기준 '+late(p)+'초','전원과 수집 주기, 통신 상태를 확인하세요.')
  else if(!a)info='첫 측정 대기'
  else if(delay< -5)add('시각 오류','미래 시각으로 수신','장비 시간을 확인하세요.')
  else if(!usable(a))add(a.quality==='out_of_range'?'범위 이탈':'수신 오류',a.quality+' · 유효한 측정값 없음','센서 배선과 장비 응답을 확인하세요.')
  else{
    const v=a.value
    if(!inside(p,v))add('범위 이탈',v+' '+p.unit+' · '+(c.low!=null&&v<c.low?'최솟값 '+c.low+' 미만':'최댓값 '+c.high+' 초과'),'측정 단위와 변환 배율을 확인하세요.')
    const gap=b?age(now,b)-delay:0
    if(b&&gap>1.5*p.period)add('수신 공백',fmt(gap)+'초 간격 · 주기 '+p.period+'초','최근 두 측정 사이의 전송 누락을 확인하세요.')
    if(c.jump!=null&&usable(b)&&gap>0&&gap<=1.5*p.period&&Math.abs(v-b.value)>c.jump)
      add('급변',b.value+' → '+v+' · 허용 변화 '+c.jump,'직전 값과 현장 상태를 대조하세요.')
    if(c.flat!=null&&p.samples.length>=c.flat&&p.samples.slice(0,c.flat).every((s,i,arr)=>{
      const dt=i?age(now,s)-age(now,arr[i-1]):0
      return usable(s)&&s.value===v&&(!i||dt>0&&dt<=1.5*p.period)
    }))add('고정 의심',c.flat+'회 연속 '+v+' '+p.unit,'실제 환경이 일정한지, 센서가 갱신되는지 확인하세요.')
    if(c.peer&&c.delta!=null){
      const q=points.get(c.peer),r=q?.samples[0]
      if(!q||q.state!=='operating'||q.enabled===false||q.unit!==p.unit||!usable(r)||!inside(q,r.value)||
         age(now,r)< -5||age(now,r)>late(q)||Math.abs(age(now,r)-delay)>Math.max(p.period,q.period)||!inside(p,v))
        info='비교 보류 · 단위, 수신 시각과 유효 범위 확인'
      else if(Math.abs(v-r.value)>c.delta)
        add('센서 편차',q.name+' '+r.value+' · 차이 '+fmt(Math.abs(v-r.value))+' '+p.unit+' / 허용 '+c.delta,'설치 위치와 센서 보정 상태를 비교하세요.')
    }
  }
  return {status:issues.length?'점검':info?'대기':'정상',issues,info}
}

export type GatewayReport={received_at:string,pending?:number|null,held?:number|null}
export type Snapshot={now:string,points:Point[],gateways?:Record<string,GatewayReport>}
export const delayLimit=(p:Point)=>Math.max(5,1.5*p.period)
export function latency(s?:Reading){
  if(!s?.received_at)return null
  const diff=Date.parse(s.received_at)-Date.parse(s.ts)
  return Number.isFinite(diff)?diff/1000:null
}

export function historyStats(p:Point){
  let gaps=0,errors=0,delays=0,jumps=0
  const c=p.config??defaults(p)
  p.samples.forEach((s,i)=>{
    if(!usable(s))errors++
    if((latency(s)??0)>delayLimit(p))delays++
    const prev=p.samples[i+1]
    if(!prev)return
    const dt=(Date.parse(s.ts)-Date.parse(prev.ts))/1000
    if(dt>1.5*p.period)gaps++
    else if(dt>0&&c.jump!=null&&usable(s)&&usable(prev)&&Math.abs(s.value-prev.value)>c.jump)jumps++
  })
  return {errors,gaps,delays,jumps}
}

type Row={p:Point}&ReturnType<typeof inspect>
export function diagnose(rows:Row[],reports:Record<string,GatewayReport>,now:number){
  const byGateway=new Map<string,Row[]>()
  for(const row of rows){
    const p=row.p
    if(p.state!=='operating'||!p.gateway||p.gateway.startsWith('_'))continue
    if(!byGateway.has(p.gateway))byGateway.set(p.gateway,[])
    byGateway.get(p.gateway)!.push(row)
  }
  const groups=[]
  for(const [id,members] of byGateway){
    const affected=members.filter(r=>r.issues.some(i=>['결측','수신 오류','수집 중지','전송 지연'].includes(i.kind)))
    if(!affected.length)continue
    const report=reports[id]
    const seconds=report?Math.max(0,Math.floor((now-Date.parse(report.received_at))/1000)):null
    const stale=seconds!=null&&seconds>125
    const queue=!stale&&report&&((report.pending??0)>0||(report.held??0)>0)
    const stopped=affected.some(r=>r.p.enabled===false)
    const first=affected[0].p
    const sameLink=affected.length>1&&first.link&&affected.every(({p})=>p.link===first.link&&p.driver===first.driver)
    const scope=stopped?'수집 중지':stale?'게이트웨이 보고 지연':queue?'전송 대기열 확인':
      sameLink?'공통 회선 점검':affected.length>1?'여러 센서 동시 이상':'개별 센서 점검'
    const tip=stopped?'게이트웨이의 사용 설정을 확인하세요.':
      stale?'게이트웨이 전원, 에이전트 실행 상태와 서버 연결을 먼저 확인하세요.':
      queue?'보류 사유와 서버 응답을 확인하고, 전송이 재개되는지 확인하세요.':
      sameLink?first.link+' 회선의 전원, 배선, 통신 설정을 확인하세요.':
      affected.length>1?'공통 전원과 네트워크를 확인한 뒤 개별 센서를 점검하세요.':'해당 센서의 주소, 배선과 전송 주기를 확인하세요.'
    groups.push({id,scope,tip,seconds,total:members.length,affected:affected.map(r=>r.p.point_id),report,stale})
  }
  return groups.sort((a,b)=>b.affected.length-a.affected.length)
}

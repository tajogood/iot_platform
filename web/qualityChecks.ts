export type Limits={low:number|null,high:number|null,jump:number|null,flat:number|null,peer:string|null,delta:number|null}
type Reading={ts:string,value:number|null,quality:string}
export type Point={point_id:string,name:string,state:string,revision:number,version:number,unit:string,gateway:string,
  period:number,since:string,enabled:boolean|null,low?:number,high?:number,jump?:number,config?:Limits,samples:Reading[]}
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
  if(p.enabled===false)add('수집 중지',p.gateway+' 중지 상태','게이트웨이 설정을 확인하세요.')
  else if(delay>late(p))add('결측',Math.floor(delay)+'초 미수신 · 기준 '+late(p)+'초','전원과 수집 주기, 통신 상태를 확인하세요.')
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

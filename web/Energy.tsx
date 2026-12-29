import * as React from 'react'
import {useEffect, useRef, useState} from 'react'
import * as echarts from 'echarts/core'
import {BarChart} from 'echarts/charts'
echarts.use([BarChart])

const periods = [
  {name:'15분별', step:900, count:96, description:'최근 24시간', interval:'15m'},
  {name:'시간별', step:3600, count:168, description:'최근 7일', interval:'1h'},
  {name:'일별', step:86400, count:365, description:'최근 365일', interval:'1d'}
]
type Bin = {corrected:boolean,ts:string, value:number|null, coverage:number}
type Result = {interval:string, readings:Bin[], missing_ratio:number}
const fmt = (ts:string) => new Date(Date.parse(ts)+9*3600000).toISOString().slice(0,16).replace('T',' ')

function Bars({data}:{data:Result}){
  const ref=useRef<HTMLDivElement>(null)
  useEffect(()=>{
    const chart=echarts.init(ref.current!)
    const resize=()=>chart.resize()
    window.addEventListener('resize',resize)
    chart.setOption({
      animation:false, grid:{left:44,right:18,top:15,bottom:32},
      tooltip:{trigger:'axis',confine:true,formatter:(items:{dataIndex:number}[])=>{
        const row=data.readings[items[0].dataIndex]
        return fmt(row.ts)+(row.corrected?' · 보정':'')+'<br/>'+(row.value===null?'자료 없음':Number(row.value).toFixed(3)+' kWh')
      }},
      xAxis:{type:'category',data:data.readings.map(r=>fmt(r.ts)),
        axisLabel:{hideOverlap:true,formatter:(s:string)=>data.interval==='15m'?s.slice(11):s.slice(5,10)},
        axisTick:{show:false}},
      yAxis:{type:'value',splitNumber:4,splitLine:{lineStyle:{color:'#e4ece9'}}},
      series:[{type:'bar',data:data.readings.map(r=>r.value),color:'#007c6b',barMaxWidth:16}]
    })
    const node=ref.current!
    node.dataset.rendered=data.interval
    return ()=>{delete node.dataset.rendered;window.removeEventListener('resize',resize);chart.dispose()}
  },[data])
  return <div ref={ref} style={{height:220}} aria-label="기간별 전력 사용량"/>
}

export function Energy(){
  const [period,setPeriod]=useState(0)
  const [data,setData]=useState<Result>()
  const [failed,setFailed]=useState(false)
  const [notice,setNotice]=useState('')
  const p=periods[period]
  useEffect(()=>{
    let active=true
    async function load(){
      const step=p.step*1000, offset=9*3600000
      const end=Math.floor((Date.now()+offset)/step)*step-offset
      const params=new URLSearchParams({start:new Date(end-step*p.count).toISOString(),
        end:new Date(end).toISOString(),interval:p.interval,point_id:'mediaart.exhibition1.hvac.energy_kwh'})
      try {
        const res=await fetch('/local/aggregates?'+params,{signal:AbortSignal.timeout(6000)})
        if(!res.ok)throw Error()
        const next=await res.json()
        if(active){setData(next);setFailed(false)}
      }catch{if(active)setFailed(true)}
    }
    void load()
    const timer=setInterval(load,30000)
    return ()=>{active=false;clearInterval(timer)}
  },[p])
  useEffect(()=>{
    async function check(){
      const params=new URLSearchParams({start:new Date(Date.now()-86400000).toISOString(),end:new Date().toISOString()})
      try{
        const res=await fetch('/local/meter-events?'+params)
        if(!res.ok)throw Error()
        const {events}=await res.json()
        const reset=events.find((e:{reason:string})=>e.reason==='reset')
        setNotice(reset?fmt(reset.ts)+' 누적값 감소 · 계량기 교체 또는 초기화 여부를 확인하세요.':'')
      }catch{setNotice('계량기 이상 기록을 조회할 수 없습니다.')}
    }
    void check()
    const timer=setInterval(check,15000)
    return ()=>clearInterval(timer)
  },[])
  const rows=data?.interval===p.interval?data.readings:[]
  const complete=rows.filter(r=>r.value!==null)
  return <section className="panel history">
    <div className="top"><b>냉난방 전력 사용량</b><small>{p.description} · kWh</small></div>
    <div className="periods">{periods.map((item,i)=><button key={item.interval}
      aria-pressed={i===period} onClick={()=>{setPeriod(i);setFailed(false)}}>{item.name}</button>)}</div>
    {notice&&<p role="alert" className="alarm">{notice}</p>}
    {failed?<p>사용량을 불러오지 못했습니다.</p>:!rows.length?<p>사용량 조회 중</p>:
      <>{complete.length&&data?<Bars data={data}/>:<p>자료 없음 · 연속된 측정값이 있는 전체 구간부터 표시합니다.</p>}
      <small>{rows.some(r=>r.corrected)?'보정 포함 · ':''}사용량 확인 {complete.length} / {rows.length}구간 · 측정값 누락 {((data?.missing_ratio??0)*100).toFixed(1)}%</small></>}
  </section>
}

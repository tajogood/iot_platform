import {Console, tabs} from './Console'
import {Alerts} from './Alerts'
import {Energy} from './Energy'
import {Devices} from './Devices'
import * as React from 'react'
import {useEffect, useRef, useState} from 'react'
import {createRoot} from 'react-dom/client'
import * as echarts from 'echarts/core'
import {LineChart} from 'echarts/charts'
import {GridComponent, TooltipComponent} from 'echarts/components'
import {CanvasRenderer} from 'echarts/renderers'
echarts.use([LineChart, GridComponent, TooltipComponent, CanvasRenderer])
import './style.css'

type Row = {corrected:boolean,ts: string, value: number|null, quality: 'good'|'comm_error'|'stale'|'out_of_range'}
const clock = new Intl.DateTimeFormat('ko-KR', {
  timeZone:'Asia/Seoul', hourCycle:'h23',hour:'2-digit',minute:'2-digit',second:'2-digit'
})
function time(ts:string) {return clock.format(new Date(ts))}

function Trend({rows}:{rows:Row[]}) {
  const node = useRef<HTMLDivElement>(null)
  const chart = useRef<echarts.ECharts|null>(null)
  useEffect(()=>{
    const c = echarts.init(node.current!)
    chart.current = c
    const resize = ()=>c.resize()
    window.addEventListener('resize',resize)
    return ()=>{window.removeEventListener('resize',resize); c.dispose()}
  },[])
  useEffect(()=>{
    chart.current?.setOption({
      animation:false, grid:{left:44,right:32,top:16,bottom:34},
      tooltip:{trigger:'axis'},
      xAxis:{type:'category',data:rows.map(r=>time(r.ts)),boundaryGap:false,
        axisLabel:{color:'#647771',hideOverlap:true},axisLine:{show:false},axisTick:{show:false}},
      yAxis:{type:'value',scale:true,splitNumber:4,splitLine:{lineStyle:{color:'#e4ece9'}}},
      series:[{name:'전력 (kW)',type:'line',step:'end',symbolSize:5,
        showSymbol:rows.length<12,data:rows.map(r=>r.value),color:'#008873',
        areaStyle:{color:new echarts.graphic.LinearGradient(0,0,0,1,[
          {offset:0,color:'#65d4b580'},{offset:1,color:'#65d4b505'}])}}]
    })
  },[rows])
  return <div ref={node} style={{height:260}} aria-label="최근 전력 추이"/>
}

function App(){
  const [tab,select]=useState(0)
  const [rows,setRows]=useState<Row[]>([])
  const [failed,setFailed]=useState(false)
  const [now,setNow]=useState(Date.now())
  useEffect(()=>{
    let active=true
    async function poll(){
      try {
        const response=await fetch('/local/current',{cache:'no-store',signal:AbortSignal.timeout(2500)})
        if(!response.ok) throw Error()
        const data=await response.json()
        if(active){setRows(data.readings);setFailed(false)}
      } catch {if(active)setFailed(true)}
      if(active){setNow(Date.now());setTimeout(()=>{if(active) void poll()},500)}
    }
    void poll()
    return ()=>{active=false}
  },[])
  const last=rows.at(-1)
  const status=failed?'서버 연결 실패':!last?'수신 대기':now-Date.parse(last.ts)>5000?'자료 지연':
    last.quality==='stale'?'자료 지연':last.quality==='out_of_range'?'측정 범위 초과':last.quality==='comm_error'?'전력계 통신 실패':'정상 수신'
  const valid=status==='정상 수신'
  const values=rows.flatMap(r=>r.value===null?[]:[r.value])
  return <main>
    <header><b><i>∿</i> 미디어아트관</b><span>모의 자료</span></header>
    <nav>{tabs.map((t,i)=><button key={t} aria-current={tab===i?'page':undefined} onClick={()=>select(i)}>{t}</button>)}</nav>
    <h1>{tab===0?'통합 현황':tabs[tab]}</h1>
    <Console key={tab} tab={tab}/>
    {tab===0&&<>
    <section>
      <article>
        <div className="top">제1전시실 · 냉난방 <strong className={valid?'ok':''}>{status}</strong></div>
        <div className="number"><output data-ts={last?.ts}>{valid?last?.value?.toFixed(2):'—'}</output> kW</div>
        {last?.corrected?'보정 · ':''}마지막 측정　{last?time(last.ts)+' KST':'—'}
      </article>
      <aside><b>전력계 정보</b>
        <p>수집 장치 <b>GW-01</b></p><p>통신 방식 <b>Modbus TCP</b></p><p>수집 주기 <b>1초</b></p>
      </aside>
    </section>
    <Devices/>
    <Alerts/>
    <div className="panel"><div className="top"><b>최근 전력 추이</b><small>최근 60건 · kW</small></div>
      <Trend rows={rows}/>
      <small>{values.length?'최저 '+Math.min(...values).toFixed(2)+' kW　 /　 최고 '+Math.max(...values).toFixed(2)+' kW':'정상 자료 없음'}</small>
    </div>
    <Energy/></>}
    {tab===1&&<Energy/>}
    {(tab===4||tab===9)&&<Alerts initialSettings={tab===9}/>}
    <footer>법정 소방설비의 경보를 따르세요.</footer>
  </main>
}
createRoot(document.getElementById('root')!).render(<App/>)

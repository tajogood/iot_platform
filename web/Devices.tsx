import * as React from 'react'
import {useEffect, useState} from 'react'

type Reading = {value:number|null, quality:string, ts:string}
type Health = {offline:boolean, apparent_lag_s:number, body?:{
  low_disk:boolean, pending:number, free_bytes:number, uptime_s:number
}}

export function Devices(){
  const [readings,setReadings]=useState<(Reading|null)[]>([])
  const [health,setHealth]=useState<Health>()
  useEffect(()=>{
    let active=true
    async function refresh(){
      const load=async (path:string)=>{
        const response=await fetch('/local/'+path,{cache:'no-store',signal:AbortSignal.timeout(2500)})
        if(!response.ok) throw Error()
        return response.json()
      }
      const [points,gateway]=await Promise.allSettled([load('points'),load('gateways/gw-01')])
      if(!active)return
      setReadings(points.status==='fulfilled'?points.value:[])
      setHealth(gateway.status==='fulfilled'?gateway.value:undefined)
      setTimeout(()=>{if(active)void refresh()},1000)
    }
    void refresh()
    return ()=>{active=false}
  },[])
  function label(row:Reading|null, contact:boolean){
    if(!row)return '수신 대기'
    if(Date.now()-Date.parse(row.ts)>(contact?15000:6000))return '자료 지연'
    if(row.quality!=='good'||row.value===null)return '통신 확인 필요'
    if(contact)return row.value===1?'누수 감지':'감지 없음'
    return row.value.toFixed(1)+' °C'
  }
  const body=health?.body
  return <div className="devices">
    <div><small>전시실 온도 · BACnet/IP</small><b>{label(readings[1],false)}</b></div>
    <div><small>누적 전력량 · Modbus TCP</small><b>{!readings[3]?"수신 대기":readings[3].quality!=="good"?"통신 확인 필요":Date.now()-Date.parse(readings[3].ts)>150000?"자료 지연":readings[3].value?.toFixed(3)+" kWh"}</b></div>
    <div><small>누수 접점 · Modbus TCP</small><b className={readings[2]?.value===1?'alarm':''}>{label(readings[2],true)}</b></div>
    <div><small>GW-01 · 1분마다 보고</small>
      <b>{!health?'조회 대기':health.offline?'상태 미수신':body?.low_disk?'저장 공간 부족':
          Math.abs(health.apparent_lag_s)>5?'시간 차이 확인':'연결됨'}</b>
      {body && !health?.offline && <small>보고 시 미전송 {body.pending}건 · 여유 {(body.free_bytes/1073741824).toFixed(1)} GiB</small>}
    </div>
  </div>
}

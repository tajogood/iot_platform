import * as React from 'react'
import { useState } from 'react'

type Result = {count:number, errors:string[], keys:Record<string,string>, registered:boolean}

function download(blob:Blob, name:string) {
  const link=document.createElement('a')
  link.href=URL.createObjectURL(blob)
  link.download=name
  link.click()
  setTimeout(()=>URL.revokeObjectURL(link.href),10000)
}

export function Bulk({headers,refresh}:{headers:HeadersInit,refresh:()=>void}) {
  const [file,choose]=useState<File>()
  const [result,setResult]=useState<Result>()
  const [busy,setBusy]=useState(false)
  const [error,setError]=useState('')
  const hasKeys=result && Object.keys(result.keys).length>0
  async function submit(action:'template'|'check'|'commit') {
    setBusy(true)
    setError('')
    const template=action==='template'
    if(!template)setResult(undefined)
    try {
      const res=await fetch('/api/v1/manage/sensors/excel/'+(template?'template':'import?commit='+(action==='commit')),{
        method:template?'GET':'POST',headers,body:template?undefined:file
      })
      if(!res.ok) {
        const detail=(await res.json()).detail
        throw Error(typeof detail==='string'?detail:'파일과 관리자 권한을 확인하세요')
      }
      if(template)return download(await res.blob(),'sensors.xlsx')
      const data:Result=await res.json()
      setResult(data)
      if(data.registered)refresh()
    } catch(e) {
      setError(action==='commit'?'등록 결과를 확인할 수 없습니다. 목록을 새로고침한 후 누락된 수신 키는 재발급하세요.':String(e))
    } finally {setBusy(false)}
  }
  return <details className="sensorGuide" style={{padding:14,background:'#f0f7f8'}}>
    <summary style={{cursor:'pointer',fontWeight:700}}>엑셀 일괄 등록</summary>
    <p>예시를 참고해 ‘센서 등록’ 시트를 작성하세요. 최대 500개 · 2MB · 오류가 있으면 전체 등록을 보류합니다.</p>
    <div style={{display:'flex',flexWrap:'wrap',gap:10}}>
      <button disabled={busy} onClick={()=>submit('template')}>양식 다운로드</button>
      <button disabled={busy||hasKeys} onClick={()=>document.getElementById('bulk-file')?.click()}>엑셀 파일 선택</button>
      <input hidden id="bulk-file" type="file" aria-label="센서 엑셀 파일" accept=".xlsx" disabled={busy||hasKeys} style={{display:'none'}}
        onChange={e=>{choose(e.target.files?.[0]);e.target.value='';setResult(undefined);setError('')}}/>
      {file&&<span style={{overflowWrap:'anywhere'}}>선택한 파일 · {file.name}</span>}
      <button disabled={busy||!file||hasKeys} onClick={()=>submit('check')}>파일 검증</button>
      {result&&!result.registered&&!result.errors.length&&
        <button disabled={busy} onClick={()=>submit('commit')}>{result.count}개 등록 확정</button>}
    </div>
    {busy&&<p>처리 중…</p>}
    {error&&<p role="alert">{error}</p>}
    {result&&<div aria-live="polite">
      <p>{result.errors.length?'등록 보류 · 오류 '+result.errors.length+'건':result.count+'개 '+(result.registered?'등록 완료':'검증 완료')}</p>
      <div style={{maxHeight:210,overflow:'auto'}}>{result.errors.map(msg=><div key={msg}>{msg}</div>)}</div>
      {hasKeys&&<><p>직접 수신 키는 지금만 저장할 수 있습니다. 파일을 안전하게 보관하세요.</p>
        <button onClick={()=>download(new Blob([JSON.stringify(result.keys,null,2)],{type:'application/json'}),'sensor-keys.json')}>수신 키 저장</button>
        <button onClick={()=>setResult(undefined)}>키 확인 완료</button></>}
    </div>}
  </details>
}

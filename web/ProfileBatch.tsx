import {describe} from './RegisterFormat'
import * as React from 'react'
import {useState} from 'react'

type Model={manufacturer:string,model:string,protocol:string,interval_s:number,
  metrics:{code:string,label:string,unit:string,path:string,register:number,function?:number,data_type?:string,byte_order?:string}[]}
type Result={errors:string[],keys:Record<string,string>,count:number,registered:boolean}

export function ProfileBatch({model,send,close}:{model:Model,send:(body:object)=>Promise<Result>,close:()=>void}){
  const [raw,input]=useState('')
  const [testing,test]=useState(false)
  const [checked,show]=useState<Result>()
  const [busy,lock]=useState(false)
  const [error,fail]=useState('')
  const mqtt=model.protocol==='mqtt',mod=model.protocol==='modbus'
  const edge=model.protocol.startsWith('edge-'),rtu=model.protocol==='edge-rtu'
  const columns=['장비 ID','장비 표시명',...(edge?['게이트웨이 ID',rtu?'회선 ID':'장비 ID (기본은 -)','장치 번호']:mqtt?['MQTT 토픽']:mod?['기준 주소']:[]),'일련번호']
  const example=[1,2].map(n=>['farm.house'+n+'.env',n+'동 환경계',...(edge?['gw-02',rtu?'line1':'-',String(n)]:mqtt?['demo/house'+n+'/env']:mod?[String(n*6+10)]:[]),'SN-00'+n].join('\t')).join('\n')
  const lines=raw.replace(/\r/g,'').split('\n')
  while(lines.length&&!lines[lines.length-1].trim())lines.pop()
  const issues:string[]=[]
  const items:{prefix:string,name:string,serial:string,address?:number,topic?:string,gateway_id?:string,link?:string,device?:number}[]=lines.slice(0,50).map((line,i)=>{
    const fields=line.split('\t').map(s=>s.trim())
    const [prefix,name,third,fourth]=fields
    const serial=(edge?fields[5]:mqtt||mod?fourth:third)||''
    let issue=''
    if(fields.length>columns.length||fields.length<columns.length-1)issue='엑셀 열 수를 확인하세요'
    else if(!/^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*){2}$/.test(prefix)||prefix.length>110)issue='장비 ID는 영문 소문자로 시작하는 세 구간입니다'
    else if(!name||name.length>40||serial.length>100)issue='장비명(1~40자) 또는 일련번호(최대 100자)를 확인하세요'
    else if(edge&&(!third||!fourth||(rtu&&fourth==='-')||!/^\d+$/.test(fields[4])||+fields[4]<1||+fields[4]>247))issue='게이트웨이, 회선 또는 장비 ID와 장치 번호(1~247)를 확인하세요'
    else if(mqtt&&(!third||third.length>256||/[+#]/.test(third)))issue='와일드카드 없는 MQTT 토픽을 입력하세요'
    else if(mod&&(!/^\d+$/.test(third)||+third<10||+third>1009))issue='기준 주소는 10~1009 사이의 정수입니다'
    if(issue)issues.push((i+1)+'행 · '+issue)
    return {prefix,name,serial,...(edge?{gateway_id:third,link:fourth==='-'?'':fourth,device:Number(fields[4])}:mqtt?{topic:third}:mod?{address:Number(third)}:{})}
  })
  const count=lines.length*model.metrics.length
  if(lines.length>50||count>500)issues.unshift('한 번에 장비 50대, 센서 500개까지 가능합니다.')
  const ready=checked&&!checked.errors.length&&!checked.registered
  function clear(){show(undefined);fail('')}
  async function submit(commit:boolean){
    if(busy||issues.length||!items.length||(commit&&!ready))return
    lock(true);fail('')
    try{show(await send({items,testing,commit}))}
    catch(e){show(undefined);fail((e as Error).message)}
    finally{lock(false)}
  }
  return <div className="profileMetric batchPane">
    <b>{model.manufacturer} · {model.model} / 장비 일괄 등록</b>
    <p>{edge?(rtu?'현장 Modbus RTU':'현장 Modbus TCP'):model.protocol==='http'?'HTTP PUSH':mqtt?'외부 MQTT':'모의 Modbus TCP'} · {model.interval_s}초 · 장비당 센서 {model.metrics.length}개</p>
    {checked?.registered?<div className="converted">
      장비 {items.length}대 · 센서 {checked.count}개 등록 완료 · {testing?'시험 중':'등록 대기'}
      {!!Object.keys(checked.keys).length&&<><p>HTTP 장비 키는 지금만 표시됩니다. 장비별로 안전한 곳에 저장하세요.</p>
        {Object.entries(checked.keys).map(([id,key])=><div key={id}>POST /api/v1/devices/{id}/push<br/>X-Device-Key <code>{key}</code></div>)}</>}
      <button onClick={close}>{Object.keys(checked.keys).length?'키 저장 완료':'목록으로'}</button>
    </div>:<>
      <p>엑셀에서 아래 순서로 열을 복사해 제목 행 없이 붙여넣으세요. 일련번호는 생략할 수 있습니다.</p>
      <b>{columns.join('　/　')}</b>
      <textarea aria-label="장비 목록 붙여넣기" rows={5} maxLength={35000} disabled={busy} value={raw} placeholder={example}
        onChange={e=>{input(e.target.value);clear()}}/>
      <button disabled={busy||!!raw} onClick={()=>{input(example);clear()}}>예시 2대 채우기</button>
      <button disabled={busy} onClick={()=>{input('');clear()}}>입력 지우기</button>
      <label><input type="checkbox" checked={testing} disabled={busy} onChange={e=>{test(e.target.checked);clear()}}/> 등록 후 시험 수집 시작</label>
      <b>장비 {lines.length}대 · 센서 {count}개 예정</b>
      {!!items.length&&!issues.length&&<div className="scroll" style={{maxHeight:235,overflow:'auto'}}>
        <table><thead><tr><th>행</th><th>생성될 센서 ID</th><th>이름</th><th>단위</th><th>통신 설정</th></tr></thead>
        <tbody>{items.flatMap((r,i)=>model.metrics.map(m=><tr key={i+'-'+m.code}>
          <td>{i+1}</td><td>{r.prefix}.{m.code}</td><td>{r.name} · {m.label}</td><td>{m.unit}</td>
          <td>{edge?[r.gateway_id,r.link||'기본','#'+r.device,'FC0'+(m.function??4),m.register,describe(m)].join(' / '):mod?Number(r.address)+m.register:(mqtt?r.topic:'HTTP PUSH')+' / '+m.path}</td>
        </tr>))}</tbody></table></div>}
      {[...issues,...checked?.errors||[],error].filter(Boolean).map((v,i)=><div key={i} role="alert">{v}</div>)}
      {ready&&<p className="converted">검증 완료 · 센서 {checked.count}개 · {testing?'시험 수집':'등록 대기'}</p>}
      <button disabled={busy||!items.length||!!issues.length} onClick={()=>void submit(false)}>등록 전 검증</button>
      <button value="save" disabled={busy||!ready} onClick={()=>void submit(true)}>일괄 등록 확정</button>
      <button disabled={busy} onClick={close}>취소</button>
    </>}
  </div>
}

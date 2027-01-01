import {RegisterFormat,describe,words} from './RegisterFormat'
import {ProfileBatch} from './ProfileBatch'
import * as React from 'react'
import {useState} from 'react'
import './profiles.css'

type Metric={code:string,label:string,unit:string,path:string,register:number,function?:number,data_type?:string,byte_order?:string,
  conversion:{operation:string,operand:string,factor:number,offset:number}}
type Definition={manufacturer:string,model:string,protocol:string,interval_s:number,metrics:Metric[]}
type Profile={id:number,revision:number,config:Definition}
type Device={prefix:string,name:string,manufacturer:string,model:string,revision:number,protocol:string,count:number}
type Gateway={gateway_id:string,name:string,links?:Record<string,string>}
type Catalog={gateways?:Gateway[],profiles:Profile[],devices:Device[]}
const protocols:Record<string,string>={http:'HTTP PUSH',mqtt:'외부 MQTT',modbus:'모의 Modbus TCP','edge-modbus':'현장 Modbus TCP','edge-rtu':'현장 Modbus RTU · RS-485'}
const operations:Record<string,string>={value:'원본',add:'더하기',subtract:'빼기',multiply:'곱하기',divide:'나누기'}
const units=['degC','%','ppm','kW','kWh','bool','ug/m3','m3','count']
const metric=(code='',label='',unit='degC',path='',register=0):Metric=>({
  code,label,unit,path,register,conversion:{operation:'value',operand:'',factor:1,offset:0}})
const initial=():Definition=>({manufacturer:'',model:'',protocol:'http',interval_s:60,metrics:[
  metric('temp','온도','degC','env.temp'),metric('rh','습도','%','env.rh',1)]})
const base='sensors/profiles'
const example='{"env":{"temp":23.5,"rh":62}}'

function registers(metrics:Metric[]){
  const raw:Record<number,number>={}
  for(const m of metrics){
    raw[m.register]=10
    if(words(m)===2)raw[m.register+1]=0
  }
  return JSON.stringify(raw)
}
const field=(protocol:string)=>protocol==='edge-modbus'||protocol==='edge-rtu'
function Connection({gateways,protocol}:{gateways:Gateway[],protocol:string}){
  const [gid,choose]=useState('')
  const rtu=protocol==='edge-rtu'
  const links=Object.entries(gateways.find(g=>g.gateway_id===gid)?.links||{}).filter(([,driver])=>driver===(rtu?'rtu':'modbus'))
  return <>
    <label>현장 게이트웨이<select name="gateway_id" required value={gid} onChange={e=>choose(e.target.value)}>
      <option value="">게이트웨이 선택</option>
      {gateways.map(g=><option key={g.gateway_id} value={g.gateway_id}>{g.name} · {g.gateway_id}</option>)}
    </select></label>
    <label>{rtu?'RS-485 회선':'TCP 장비'}<select name="link" key={gid} required={rtu} disabled={!gid}>
      <option value="">{rtu?'회선 선택':'기본 장비'}</option>
      {links.map(([id])=><option key={id}>{id}</option>)}
    </select>{gid&&rtu&&!links.length&&<small>현장 콘솔에서 회선을 추가하고 다음 상태 보고 후 목록을 갱신하세요.</small>}</label>
    <label>장치 번호 (1~247)<input type="number" required min={1} max={247} name="unitId" defaultValue={1}/></label>
  </>
}

export function Profiles({api,refresh}:{api:(path:string,method?:string,body?:any)=>Promise<any>,refresh:()=>void}){
  const [batch,bulk]=useState<Profile>()
  const [search,filter]=useState('')
  const [catalog,load]=useState<Catalog>({profiles:[],devices:[]})
  const [editing,edit]=useState<Profile|null>()
  const [draft,set]=useState(initial)
  const [selected,choose]=useState<Profile>()
  const [raw,sample]=useState(example)
  const [result,display]=useState<string>('')
  const [busy,lock]=useState(false),[error,fail]=useState(''),[message,notify]=useState('')
  const [issued,issue]=useState<{prefix:string,token:string}>()
  const onsite=field(draft.protocol)
  const modbus=onsite||draft.protocol==='modbus'
  async function run(fn:()=>Promise<void>){
    lock(true);fail('');notify('')
    try{await fn()}catch(e){fail((e as Error).message)}finally{lock(false)}
  }
  async function reload(){load(await api(base))}
  function open(p:Profile|null){
    edit(p);set(p?.config||initial());choose(undefined);display('');notify('');fail('')
    sample(p&&field(p.config.protocol)?registers(p.config.metrics):p?.config.protocol==='modbus'?'{"0":235,"1":62}':example)
  }
  function patch(v:Partial<Definition>){set({...draft,...v});display('')}
  function update(i:number,v:Partial<Metric>){
    patch({metrics:draft.metrics.map((m,j)=>i===j?{...m,...v}:m)})
  }
  async function submit(test:boolean){
    if(test){
      const rows:{label:string,value:number,unit:string}[]=await api(base+'/preview','POST',{profile:draft,sample:raw})
      display(rows.map(r=>r.label+' '+Number(r.value.toPrecision(10))+' '+r.unit).join(' · '))
      return
    }
    const saved=await api(base+(editing?'?profile_id='+editing.id+'&revision='+editing.revision:''),'POST',draft)
    filter('');edit(undefined);notify('프로파일 v'+saved.revision+' 저장 완료');await reload()
  }
  async function deploy(form:HTMLFormElement,p:Profile){
    const f=new FormData(form),prefix=String(f.get('prefix')).trim()
    const r=await api(base+'/'+p.id+'/deploy','POST',{prefix,name:f.get('device'),serial:f.get('serial'),
      ...(field(p.config.protocol)?{gateway_id:f.get('gateway_id'),link:f.get('link')||'',device:Number(f.get('unitId'))}:{}),
      revision:p.revision,address:Number(f.get('address')||10),topic:f.get('topic')||'',testing:f.has('testing')})
    if(r.token)issue({prefix,token:r.token})
    notify(r.points.length+'개 항목 등록 완료 · '+(f.has('testing')?'시험 중':'등록 대기'))
    choose(undefined);refresh();await reload()
  }
  return <details className="profiles sensorGuide" onToggle={e=>{if(e.currentTarget.open)void run(reload)}}>
    <summary>장비 프로파일 · 데이터 변환</summary>
    {batch?<ProfileBatch model={batch.config} close={()=>{bulk(undefined);void run(reload)}} send={async body=>{
      const result=await api(base+'/'+batch.id+'/batch','POST',{...body,revision:batch.revision})
      if(result.registered)refresh()
      return result
    }}/>:<>
    <div className="profileBar">
      <b>제조사·모델 {catalog.profiles.length}개</b>
      <button disabled={busy} onClick={()=>void run(reload)}>목록 갱신</button>
      <button disabled={busy||!!issued} value="new" onClick={()=>open(null)}>+ 프로파일 만들기</button>
    </div>
    {editing===undefined&&!selected&&<>
      <p>제조사와 모델별로 통신 설정을 저장한 뒤 같은 모델의 장비를 엑셀에서 복사해 일괄 등록하세요.</p>
      {!!catalog.profiles.length&&<input type="search" aria-label="제조사 또는 모델 검색" placeholder="제조사, 모델, 통신 방식 검색" value={search} onChange={e=>filter(e.target.value)}/>}
    </>}
    {issued&&<div className="profileSecret">
      <b>HTTP 장비 키 · 지금만 표시됩니다</b>
      <div>POST /api/v1/devices/{issued.prefix}/push</div>
      X-Device-Key　<code>{issued.token}</code>
      <button onClick={()=>issue(undefined)}>장비 키 저장 완료</button>
    </div>}
    {message&&<div role="status">{message}</div>}
    {editing===undefined&&!selected&&catalog.profiles.filter(({config:c})=>[c.manufacturer,c.model,protocols[c.protocol]].join(' ').toLowerCase().includes(search.trim().toLowerCase())).map(p=><div className="profileBar" key={p.id}>
      <div><b>{p.config.manufacturer} · {p.config.model}　v{p.revision}</b>
        <div>{protocols[p.config.protocol]} · {p.config.interval_s}초 · {p.config.metrics.map(m=>m.label).join(', ')}</div></div>
      <button value="new" disabled={busy||!!issued} onClick={()=>{bulk(p);fail('');notify('')}}>장비 일괄 등록</button>
      <button disabled={busy||!!issued} onClick={()=>{open(p);edit(null);set({...p.config,model:''})}}>새 모델로 복제</button>
      <button disabled={busy||!!issued} onClick={()=>open(p)}>프로파일 수정</button>
      <button disabled={busy||!!issued} onClick={()=>{choose(p);fail('');notify('')}}>장비 추가</button>
    </div>)}
    {editing!==undefined&&<form onSubmit={e=>{e.preventDefault();void run(()=>submit((e.nativeEvent as SubmitEvent).submitter?.getAttribute('value')==='test'))}}>
      <fieldset disabled={busy}>
      <b>{editing?'수정한 설정은 새로 등록할 장비에만 적용됩니다.':'온습도 예시에서 시작하거나 항목을 변경하세요.'}</b>
      {!editing&&<div className="profileBar">
        <b>측정 항목 템플릿</b>
        {onsite&&<button type="button" onClick={()=>{
          const metrics=[
            {...metric('temp','온도','degC','value',0),data_type:'int16',conversion:{...metric().conversion,factor:0.1}},
            {...metric('energy','누적 전력량','kWh','value',1),data_type:'uint32'},
            {...metric('power','순시 전력','kW','value',3),data_type:'float32'}]
          patch({metrics})
          sample('{"0":65511,"1":1,"2":190,"3":16828,"4":0}')
        }}>음수·32비트 예시</button>}
        {['온습도','공기질','전력','접점'].map((label,i)=><button type="button" key={label} onClick={()=>{
          const metrics=[initial().metrics,[metric('co2','이산화탄소','ppm','co2',2),metric('pm25','미세먼지','ug/m3','pm25',4)],
            [metric('power','소비 전력','kW','power',3)],[metric('door','문 열림','bool','door')]][i]
          patch({metrics:modbus?metrics.map(m=>({...m,path:'value'})):metrics})
          sample(modbus?JSON.stringify(Object.fromEntries(metrics.map(m=>[m.register,10]))):[example,'{"co2":640,"pm25":12}','{"power":3.4}','{"door":1}'][i])
        }} disabled={modbus&&i===3}>{label}</button>)}
      </div>}
      <div className="profileGrid">
        <label>제조사<input required maxLength={40} value={draft.manufacturer} onChange={e=>patch({manufacturer:e.target.value})}/></label>
        <label>모델명<input required maxLength={50} value={draft.model} onChange={e=>patch({model:e.target.value})}/></label>
        <label>프로파일 통신<select value={draft.protocol} onChange={e=>{
          const protocol=e.target.value
          sample(field(protocol)?registers(draft.metrics):protocol==='modbus'?'{"0":235,"1":62}':example)
          patch({protocol,metrics:draft.metrics.map(m=>protocol==='modbus'||field(protocol)?{...m,...(field(protocol)?{}:{data_type:'uint16',byte_order:'big'}),function:4,path:'value',conversion:{
            factor:Math.abs(m.conversion.factor),offset:0,operation:'value',operand:''}}:{...m,function:4,data_type:'uint16',byte_order:'big'})})
        }}>{Object.entries(protocols).map(([k,v])=><option value={k} key={k}>{v}</option>)}</select></label>
        <label>측정 주기 (초)<input type="number" required min={1} max={3600} defaultValue={draft.interval_s} onChange={e=>patch({interval_s:+e.target.value})}/></label>
      </div>
      <div>{onsite?'장비 매뉴얼의 0 기준 주소를 입력하세요. 확장 형식은 v1.6 이상이 필요합니다. 32비트는 연속된 주소 두 개를 사용합니다. 변환 후 배율을 곱합니다.':modbus?'기준 주소에 상대 주소를 더합니다. 모의 장비의 단위 규칙과 양수 배율을 사용하세요.':
        '먼저 두 JSON 경로의 값을 연산합니다. 결과에 배율을 곱하고 보정값을 더합니다.'}</div>
      {draft.metrics.map((m,i)=>{
        const c=m.conversion
        const convert=(part:Partial<Metric['conversion']>)=>update(i,{conversion:{...c,...part}})
        return <div className="profileMetric" key={i+"-"+draft.metrics.length+"-"+draft.protocol}>
          <div className="profileBar"><b>측정 항목 {i+1}</b>
            <button type="button" disabled={draft.metrics.length===1} onClick={()=>patch({metrics:draft.metrics.filter((_,j)=>j!==i)})}>항목 제거</button></div>
          <div className="profileGrid">
            <label>항목 코드<input required pattern="[a-z][a-z0-9_]{0,29}" value={m.code} onChange={e=>update(i,{code:e.target.value})}/></label>
            <label>항목명<input required maxLength={36} value={m.label} onChange={e=>update(i,{label:e.target.value})}/></label>
            <label>결과 단위<select value={m.unit} onChange={e=>update(i,{unit:e.target.value,...(e.target.value==='bool'?{conversion:metric().conversion}:{})})}>
              {units.map(u=><option key={u}>{u}</option>)}</select></label>
            {onsite&&<RegisterFormat value={{data_type:m.data_type,byte_order:m.byte_order}} onChange={f=>update(i,f)}/>}
            {onsite&&<label>읽기 방식<select value={m.function??4} disabled={draft.protocol!=='edge-rtu'} onChange={e=>update(i,{function:+e.target.value})}>
              <option value={4}>FC04 · 입력</option>{draft.protocol==='edge-rtu'&&<option value={3}>FC03 · 보유</option>}</select></label>}
            {modbus?<label>{onsite?'레지스터 주소':'상대 주소'}<input type="number" min={0} max={onsite?65536-words(m):999} required value={m.register} onChange={e=>update(i,{register:+e.target.value})}/></label>:
              <label>원본 경로<input required maxLength={120} value={m.path} onChange={e=>update(i,{path:e.target.value})}/></label>}
            {!modbus&&m.unit!=='bool'&&<>
              <label>연산<select value={c.operation} onChange={e=>convert({operation:e.target.value,operand:''})}>
                {Object.entries(operations).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
              {c.operation!=='value'&&<label>두 번째 경로<input required value={c.operand} onChange={e=>convert({operand:e.target.value})}/></label>}
            </>}
            {m.unit!=='bool'&&<label>배율<input required type="number" step="any" min={modbus?0:undefined} defaultValue={c.factor} onChange={e=>convert({factor:+e.target.value})}/></label>}
            {!modbus&&m.unit!=='bool'&&<label>보정값<input required type="number" step="any" defaultValue={c.offset} onChange={e=>convert({offset:+e.target.value})}/></label>}
          </div>
        </div>
      })}
      <button type="button" disabled={draft.metrics.length>=32} onClick={()=>patch({metrics:[...draft.metrics,metric('','','degC','value',onsite?Math.max(...draft.metrics.map(m=>m.register+words(m))):draft.metrics.length)]})}>+ 측정 항목</button>
      {onsite&&<div className="profileBar"><span>주소별 원본 정수(0~65535)를 입력하세요. FLOAT32 · ABCD 예시 {'{"0":16828,"1":0}'} → 23.5</span>
        <button type="button" onClick={()=>{sample(registers(draft.metrics));display('')}}>현재 주소로 시험값 초기화</button></div>}
      <label>시험 JSON{onsite?' · 레지스터 주소별 원본값':modbus?' · 상대 주소별 원본값':''}<textarea rows={3} maxLength={65536} value={raw} onChange={e=>{sample(e.target.value);display('')}}/></label>
      {result&&<div className="converted">{result}</div>}
      <button value="test">변환 시험</button><button value="save">프로파일 저장</button>
      <button type="button" onClick={()=>{edit(undefined);fail('')}}>작성 취소</button>
      </fieldset>
    </form>}
    {selected&&<form onSubmit={e=>{e.preventDefault();const form=e.currentTarget;void run(()=>deploy(form,selected))}}>
      <b>{selected.config.manufacturer} · {selected.config.model}　v{selected.revision}</b>
      {field(selected.config.protocol)&&<div className="converted">{protocols[selected.config.protocol]} · {selected.config.interval_s}초
        {selected.config.metrics.map(m=><div key={m.code}>{m.label} · {describe(m)} · FC0{m.function??4} / {m.register} × {m.conversion.factor} {m.unit}</div>)}</div>}
      <div>{selected.config.metrics.map(m=>m.code+' ('+m.unit+')').join(' · ')}</div>
      <div className="profileGrid">
        <label>장비 ID (3구간)<input name="prefix" required placeholder="farm.house1.env" maxLength={110}/></label>
        <label>장비 표시명<input required maxLength={40} name="device"/></label>
        {field(selected.config.protocol)&&<Connection gateways={catalog.gateways||[]} protocol={selected.config.protocol}/>}
        <label>일련번호<input maxLength={100} name="serial"/></label>
        {selected.config.protocol==='mqtt'&&<label>장비 토픽<input required name="topic" maxLength={256}/></label>}
        {selected.config.protocol==='modbus'&&<label>기준 주소<input required type="number" min={10} max={1009} name="address" defaultValue={10}/></label>}
      </div>
      <label><input type="checkbox" name="testing" defaultChecked={field(selected.config.protocol)}/> 등록과 동시에 시험 수집 시작</label>
      <button value="save" disabled={busy}>장비 및 항목 등록</button>
      <button type="button" disabled={busy} onClick={()=>{choose(undefined);fail('')}}>등록 취소</button>
    </form>}
    {error&&<div role="alert">{error}</div>}
    {!!catalog.devices.length&&<details><summary>프로파일 등록 장비 {catalog.devices.length}대</summary>
      {catalog.devices.map(d=><div key={d.prefix} className="profileBar">
        <div><b>{d.name} · {d.prefix}</b><div>{d.manufacturer} {d.model} v{d.revision} · {protocols[d.protocol]} · {d.count}개</div></div>
        {d.protocol==='http'&&<button disabled={busy||!!issued} onClick={()=>{
          if(confirm(d.name+' 기존 장비 키를 만료하고 재발급할까요?'))void run(async()=>{
            const r=await api(base+'/devices/'+d.prefix+'/rotate','POST')
            issue({prefix:d.prefix,token:r.token})
          })
        }}>HTTP 장비 키 재발급</button>}
      </div>)}</details>}
    </>}
  </details>
}

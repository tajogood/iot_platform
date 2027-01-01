import * as React from 'react'

export type Format={data_type?:string,byte_order?:string}
const kinds={uint16:'UINT16 · 부호 없음',int16:'INT16 · 부호 있음',uint32:'UINT32 · 부호 없음',
  int32:'INT32 · 부호 있음',float32:'FLOAT32 · 실수'}
const orders=(wide:boolean):Record<string,string>=>wide?
  {big:'ABCD',byte:'BADC',word:'CDAB',little:'DCBA'}:{big:'AB',byte:'BA'}
export const words=(v:Format)=>v.data_type?.endsWith('32')?2:1
export const describe=(v:Format)=>(v.data_type||'uint16').toUpperCase()+' · '+orders(words(v)===2)[v.byte_order||'big']

export function RegisterFormat({value,onChange}:{value?:Format,onChange?:(f:Format)=>void}){
  const [local,set]=React.useState<Format>({})
  const v=value||local, change=onChange||set,wide=words(v)===2
  return <>
    <label>데이터 형식<select name="data_type" value={v.data_type||'uint16'}
      onChange={e=>change({data_type:e.target.value,byte_order:'big'})}>
      {Object.entries(kinds).map(([key,label])=><option key={key} value={key}>{label}</option>)}
    </select></label>
    <label>바이트 순서<select name="byte_order" value={v.byte_order||'big'}
      onChange={e=>change({...v,byte_order:e.target.value})}>
      {Object.entries(orders(wide)).map(([key,label])=><option key={key} value={key}>{label}</option>)}
    </select><small>{wide?'연속 2개 · 시작 주소 최대 65534':'레지스터 1개'} · A는 최상위 바이트</small></label>
  </>
}

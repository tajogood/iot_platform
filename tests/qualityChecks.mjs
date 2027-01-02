// Run with Node 24: node --test tests/qualityChecks.mjs
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {inspect,defaults} from '../web/qualityChecks.ts'
const now=Date.now()
const ts=seconds=>new Date(now-seconds*1000).toISOString()
const sample=(v,age=0)=>({ts:ts(age),value:v,quality:'good'})
const p={state:'operating',point_id:'A',unit:'degC',period:5,since:ts(40),samples:[sample(24),sample(20,5)]}
const q={...p,name:'기준',point_id:'B',samples:[sample(20)]}
const check=(limits={},changes={},reference=q)=>inspect({...p,...changes,config:{...defaults(p),...limits}},new Map([['B',reference]]),now)
const kinds=(...args)=>check(...args).issues.map(i=>i.kind)
test('inclusive boundaries and jump',()=>{
  assert.deepEqual(kinds({low:24,jump:4}),[])
  assert.deepEqual(kinds({high:23,jump:3}),['범위 이탈','급변'])
})
test('missing, waiting and maintenance',()=>{
  assert.deepEqual(kinds({},{samples:[]}),['결측'])
  assert.equal(check({},{samples:[],since:ts(2)}).status,'대기')
  assert.equal(check({},{samples:[],state:'maintenance'}).status,'제외')
  assert.deepEqual(kinds({},{samples:[sample(5,16)]}),['결측'])
})
test('gaps interrupt jump and flat checks',()=>{
  assert.deepEqual(kinds({jump:1},{samples:[sample(24),sample(10,15)]}),['수신 공백'])
  assert.deepEqual(kinds({flat:3},{samples:[0,5,10].map(t=>sample(20,t))}),['고정 의심'])
  assert.deepEqual(kinds({flat:3},{samples:[0,5,20].map(t=>sample(20,t))}),[])
})
test('only compare valid matching sensors in time',()=>{
  const c={peer:'B',delta:3}
  assert.deepEqual(kinds(c),['센서 편차'])
  for(const opt of [{unit:'%'},{enabled:false},{samples:[sample(18,12)]},{samples:[sample(18,20)]},{samples:[{...sample(null),quality:'comm_error'}]}])
    assert.equal(check(c,{}, {...q,...opt}).status,'대기')
})
test('ignore invalid and future readings',()=>{
  assert.deepEqual(kinds({jump:1},{samples:[{...sample(null),quality:'comm_error'}]}),['수신 오류'])
  assert.deepEqual(kinds({},{samples:[sample(30,-10)]}),['시각 오류'])
})

import {diagnose,historyStats,latency} from '../web/qualityChecks.ts'
const received=(value,measured,arrived)=>({...sample(value,measured),received_at:ts(arrived)})
test('separate historical replay, transport lag and missing samples',()=>{
  assert.deepEqual(kinds({},{samples:[received(0,80,1)]}),['전송 지연'])
  assert.deepEqual(kinds({},{samples:[received(0,100,80)]}),['전송 지연','결측'])
  assert.deepEqual(kinds({},{samples:[received(0,7.5,0)]}),[])
  assert.deepEqual(kinds({},{samples:[received(0,8,0)]}),['전송 지연'])
  assert.deepEqual(kinds({},{enabled:false,samples:[received(0,8,0)]}),['수집 중지'])
  assert.equal(latency(sample(0)),null)
})
test('count only contiguous valid jumps in sample history',()=>{
  const rows=[received(0,0,0),sample(9,5),sample(20,20),{...sample(null,25),quality:'comm_error'},received(5,30,3)]
  assert.deepEqual(historyStats({...p,jump:2,samples:rows}),{errors:1,gaps:1,delays:1,jumps:1})
})
test('scope communication faults to operating gateway members and prefer fresh reports',()=>{
  const row=(id,props={})=>{
    const point={...p,point_id:id,gateway:'gw-a',link:'bus',driver:'rtu',samples:[],...props}
    return {p:point,...inspect(point,new Map(),now)}
  }
  const rows=[row('a'),row('b'),row('c',{state:'maintenance'}),row('d',{gateway:'_direct'}),
    row('e',{gateway:'_mqtt'}),row('f',{samples:[sample(25)],high:10})]
  const group=(s,pending=0)=>diagnose(rows,{'gw-a':{received_at:ts(s),pending}},now)
  assert.equal(group(125).length,1)
  assert.deepEqual(group(125)[0].affected,['a','b'])
  assert.equal(group(125)[0].total,3)
  assert.equal(group(125)[0].scope,'공통 회선 점검')
  assert.equal(group(5,2)[0].scope,'전송 대기열 확인')
  assert.equal(group(126,2)[0].scope,'게이트웨이 보고 지연')
  assert.equal(diagnose([row('a'),row('b',{link:'other'})],{},now)[0].scope,'여러 센서 동시 이상')
})

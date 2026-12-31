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

// Exercise the real runner against in-memory browser APIs. No AO3 traffic.
import test from 'node:test'
import assert from 'node:assert/strict'
import {readFile} from 'node:fs/promises'
import {origin} from './core.mjs'
const code=(await readFile(new URL('runner.js',import.meta.url),'utf8'))
  .replace("'./core.mjs'",JSON.stringify(new URL('core.mjs',import.meta.url).href))
  .split('for(;;)')[0]+'export {command,state,tick}'
let saved, seq=0, saves=0
globalThis.indexedDB={open(){
  const req={result:{transaction(){
    const tx={objectStore:()=>({
      get:()=>({result:structuredClone(saved)}),
      put:v=>{saved=structuredClone(v);return {}}
    })}
    queueMicrotask(()=>tx.oncomplete())
    return tx
  }}}
  queueMicrotask(()=>req.onsuccess())
  return req
}}
globalThis.chrome={runtime:{
  onMessage:{addListener(){}},
  sendMessage:async m=>m.op==='save'?++saves:m.op==='status'?'complete':true
}}
const boot=()=>import('data:text/javascript;base64,'+Buffer.from(code).toString('base64')+'#'+(++seq))
const add={op:'add',url:origin+'/works/17',visible:{href:origin+'/downloads/17/test.epub'},mode:'skip',naming:'id'}
function response(status) {
  globalThis.fetch=async url=>({url,status,headers:new Headers(),ok:status===200,
    blob:async()=>new Blob(['PK\x03\x04mimetypeapplication/epub+zip'])})
}
test('pause, restart, resume, complete, then deduplicate',async()=>{
  saved=null
  let r=await boot()
  await r.command(add)
  const key=r.state.jobs[0].key
  await r.command({op:'pause',key})
  r=await boot()
  assert.equal(r.state.jobs[0].status,'paused')
  await r.command({op:'resume',key})
  response(200)
  await r.tick()
  r=await boot()
  await r.tick()
  assert.equal(r.state.jobs[0].status,'done')
  await r.command(add)
  await r.tick()
  assert.equal(r.state.jobs[0].items[0].result,'skip')
  assert.equal(saves,1)
})
test('offline backoff survives restart, cancellation stops the queue',async()=>{
  saved=null
  const r=await boot()
  await r.command(add)
  globalThis.fetch=async()=>{throw TypeError('offline')}
  await r.tick()
  const after=await boot()
  const j=after.state.jobs[0]
  assert.equal(j.error,'NETWORK')
  assert.ok(after.state.until>Date.now())
  await after.command({op:'cancel',key:j.key})
  await after.tick()
  assert.equal(j.status,'cancelled')
})
test('verification pauses immediately',async()=>{
  saved=null
  const r=await boot()
  await r.command(add)
  response(403)
  await r.tick()
  assert.equal(r.state.jobs[0].status,'paused')
  assert.equal(r.state.jobs[0].error,'CHECK')
})
test('legacy EPUB history does not skip HTML for the same work',async()=>{
  saved={jobs:[],history:{17:{stamp:'old'}},until:0}
  const r=await boot()
  await r.command({...add,format:'html',visible:{links:[origin+'/downloads/17/test.html']}})
  globalThis.fetch=async url=>({url,status:200,headers:new Headers({'content-type':'text/html'}),ok:true,
    blob:async()=>new Blob(['<div id="chapters">Work</div>'])})
  await r.tick()
  assert.equal(r.state.jobs[0].items[0].result,'done')
  assert.ok(saved.history['17.html'])
  assert.equal(saved.history[17].stamp,'old')
})

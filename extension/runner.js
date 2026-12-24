import {origin,matchLink,formats,source,workId,listing,details,delay,valid,filename,skip} from './core.mjs'
const worker = (op,data={})=>chrome.runtime.sendMessage({to:'worker',op,...data})
const db = await new Promise((resolve,reject)=>{
  const req = indexedDB.open('archive',1)
  req.onupgradeneeded = ()=>req.result.createObjectStore('queue')
  req.onsuccess = ()=>resolve(req.result)
  req.onerror = ()=>reject(req.error)
})
function store(value) {
  return new Promise((resolve,reject)=>{
    const tx = db.transaction('queue',value?'readwrite':'readonly')
    const os = tx.objectStore('queue')
    const request = value ? os.put(value,1) : os.get(1)
    tx.oncomplete = ()=>resolve(request.result)
    tx.onabort = ()=>reject(tx.error)
  })
}
const state = await store() || {jobs:[],history:{},until:0}
const active = ()=>state.jobs.some(j=>j.status==='run')
let writes = Promise.resolve()
function persist() {
  const snapshot = structuredClone(state)
  writes = writes.then(()=>store(snapshot)).catch(e=>{
    for (const j of state.jobs) if(j.status==='run') Object.assign(j,{status:'paused',error:'DB'})
    console.error(e)
  })
  return writes
}
function command(m) {
  if (m.op==='list') return {jobs:state.jobs,until:state.until}
  if (m.op==='add') {
    const url = source(m.url)
    const id = workId(url)
    const format=m.format || 'epub'
    if(!formats.includes(format)) throw Error('FORMAT')
    state.jobs.unshift({key:crypto.randomUUID(),format,url,mode:m.mode,naming:m.naming,all:m.all,
      next:id?'':url,pages:[],items:id?[{id,title:id,stamp:'',visible:m.visible}]:[],status:'run',error:''})
  } else {
    const j = state.jobs.find(j=>j.key===m.key)
    if (!j) return
    if (m.op==='pause') j.status='paused'
    if (m.op==='cancel') j.status='cancelled'
    if (m.op==='remove' && j.status!=='run') state.jobs.splice(state.jobs.indexOf(j),1)
    if (m.op==='retry' || m.op==='resume') {
      if (m.op==='retry') for (const i of j.items) if(i.result==='failed') {
        delete i.result
        delete i.error
      }
      Object.assign(j,{status:'run',error:'',tries:0})
    }
  }
  return persist().then(()=>worker('active',{value:active()}))
}
chrome.runtime.onMessage.addListener((m,s,reply)=>{
  if(m.to!=='runner') return
  Promise.resolve().then(()=>command(m)).then(reply,()=>reply(false))
  return true
})
const wait = ms=>new Promise(resolve=>setTimeout(resolve,ms))
async function request(j,url,book=false) {
  j.current=url
  while(Date.now()<state.until && j.status==='run') await wait(Math.min(500,state.until-Date.now()))
  if(j.status!=='run') throw Error('STOP')
  state.until=Date.now()+5000+Math.random()*3000
  const r=await fetch(url,{credentials:'include',signal:AbortSignal.timeout(60000),cache:'no-store'})
  if(r.status===429) {
    state.until=Date.now()+delay(r.headers.get('retry-after'))
    throw Error('429')
  }
  if(new URL(r.url).origin!==origin || r.status===403 || r.status===401 ||
    r.headers.get('cf-mitigated')==='challenge' || r.url.includes('/users/login')) throw Error('CHECK')
  if(!r.ok) throw Error(String(r.status))
  if(book) {
    const format=j.format||'epub'
    if(format!=='html' && r.headers.get('content-type')?.includes('text/html')) throw Error('CHECK')
    const blob=await r.blob()
    const bytes=new Uint8Array(await blob.slice(0,format==='html'?262144:128).arrayBuffer())
    if(!valid(bytes,format)) throw Error(format==='html'?'BAD_HTML':'INVALID')
    return blob
  }
  const doc=new DOMParser().parseFromString(await r.text(),'text/html')
  if(doc.querySelector('#challenge-form, #challenge-running, #challenge-stage')) throw Error('CHECK')
  return doc
}
async function save(j,i,blob) {
  const url=URL.createObjectURL(blob)
  try {
    i.download=await worker('save',{url,name:filename(i,j.naming,j.format)})
    if(!Number.isInteger(i.download)) throw Error('SAVE')
    await persist()
    await finish(j,i)
  } finally { URL.revokeObjectURL(url) }
}
async function finish(j,i) {
  let status
  do {
    status=await worker('status',{id:i.download})
    if(status==='in_progress') await wait(750)
  } while(status==='in_progress')
  delete i.download
  if(status!=='complete') throw Error('SAVE')
  state.history[!j.format || j.format==='epub' ? i.id : i.id+'.'+j.format]={stamp:i.stamp}
  i.result='done'
}
async function step(j,i) {
  if(!i) {
    if(!j.next) { j.status='done'; return }
    const page=j.next
    const data=listing(await request(j,page),page)
    if(!data.items.length) throw Error('EMPTY')
    const known=new Set(j.items.map(w=>w.id))
    j.items.push(...data.items.filter(w=>!known.has(w.id)))
    j.pages.push(page)
    j.next=j.all && !j.pages.includes(data.next) ? data.next : ''
    return
  }
  if(Number.isInteger(i.download)) return finish(j,i)
  if(skip(state.history[!j.format || j.format==='epub' ? i.id : i.id+'.'+j.format],i,j.mode)) { i.result='skip'; return }
  const url=origin+'/works/'+i.id
  const visible=i.visible
  delete i.visible
  const format=j.format||'epub'
  const direct=matchLink(visible?.links || [visible?.href],i.id,format)
  const meta=direct
    ? {url:direct,title:visible.title||i.id,author:visible.author||'Anonymous'}
    : details(await request(j,url),i.id,format)
  i.title=meta.title
  i.author=meta.author
  const blob=await request(j,meta.url,true)
  if(j.status==='run') await save(j,i,blob)
}
async function tick() {
  const j=state.jobs.findLast(job=>job.status==='run')
  if(!j) return
  const i=j.items.find(w=>!w.result)
  try {
    await step(j,i)
    j.error=''
    j.tries=0
  } catch(e) {
    if(j.status!=='run') return
    const code=e instanceof TypeError || e.name==='TimeoutError' ? 'NETWORK' : e.message
    j.error=code
    j.tries=(j.tries||0)+1
    if(code==='429' || code==='NETWORK' || /^5\d\d$/.test(code)) {
      if(code!=='429') state.until=Date.now()+15000*2**(j.tries-1)
      if(j.tries>=4) j.status='paused'
    } else if(i && ['404','410','INVALID','FORMAT','SAVE'].includes(code)) {
      Object.assign(i,{result:'failed',error:code})
      j.tries=0
    } else j.status='paused'
  } finally {
    await persist()
    if(!active()) await worker('active',{value:false})
  }
}
await worker('active',{value:active()})
for(;;) {
  if(active()) await tick()
  else await wait(500)
}

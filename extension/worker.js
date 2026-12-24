import {source,workId} from './core.mjs'

let creating
async function start() {
  if ((await chrome.runtime.getContexts({contextTypes:['OFFSCREEN_DOCUMENT']})).length) return
  creating ??= chrome.offscreen.createDocument({
    url:'runner.html', reasons:['DOM_PARSER','BLOBS'],
    justification:'Parse AO3 pages and validate EPUB blobs before saving'
  }).finally(()=>creating=null)
  await creating
}
chrome.action.onClicked.addListener(async tab=>{
  let hash = ''
  try { hash = encodeURIComponent(source(tab.url)) } catch {}
  // Only read the visible download control after an explicit toolbar click.
  if (hash && workId(tab.url)) {
    try {
      const [{result}] = await chrome.scripting.executeScript({
        target:{tabId:tab.id},
        func:()=>({
          href:[...document.querySelectorAll('li.download a')].find(a=>a.textContent.trim()==='EPUB')?.href,
          title:document.querySelector('h2.title')?.textContent.trim(),
          author:document.querySelector('h3.byline a[rel="author"]')?.textContent.trim()
        })
      })
      if(result?.href) await chrome.storage.session.set({[hash]:result})
    } catch { /* Fall back to fetching the work page. */ }
  }
  chrome.tabs.create({url:chrome.runtime.getURL('index.html')+'#'+hash})
})
async function wake() {
  if ((await chrome.storage.local.get('active')).active) {
    await chrome.alarms.create('resume',{periodInMinutes:1})
    await start()
  }
}
chrome.runtime.onStartup.addListener(wake)
chrome.runtime.onInstalled.addListener(wake)
chrome.alarms.onAlarm.addListener(()=>start())
async function handle(m) {
  switch(m.op) {
    case 'open': await start(); return true
    case 'active':
      await chrome.storage.local.set({active:m.value})
      if (m.value) await chrome.alarms.create('resume',{periodInMinutes:1})
      else await chrome.alarms.clear('resume')
      return true
    case 'save':
      if (!m.url.startsWith('blob:'+chrome.runtime.getURL(''))) throw Error('BLOB')
      return chrome.downloads.download({url:m.url,filename:m.name,conflictAction:'uniquify',saveAs:false})
    case 'status':
      return (await chrome.downloads.search({id:m.id}))[0]?.state || 'interrupted'
  }
}
chrome.runtime.onMessage.addListener((m,s,reply)=>{
  if (m.to!=='worker') return
  handle(m).then(reply,()=>reply(null))
  return true
})

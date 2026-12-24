import {origin,source,matchLink,workId} from './core.mjs'
const $=id=>document.getElementById(id)
const dict={
 heading:['添加下载','Add a download'],link:['作品、作者作品列表、标签、搜索结果或收藏夹链接','AO3 work, works list, tag, search results or bookmarks'],
 all:['从当前页到末页','Current through last page'],one:['仅当前页','Current page only'],
 update:['只下载新增和更新','New & changed'],skipMode:['跳过已下载','Skip downloaded'],force:['全部重新下载','Download all again'],
 folder:['作者 / 标题 [ID]','Author / Title [ID]'],title:['标题 [ID]','Title [ID]'],add:['加入队列','Add to queue'],
 note:['保存至下载目录下的 AO3 文件夹。关闭本页后继续处理，请保持浏览器和网络连接。','Saved under Downloads / AO3. Keep the browser online. You can close this tab.'],
 queue:['下载任务','Queue'],empty:['还没有任务。打开 AO3 页面后点击扩展图标即可带入链接。','No tasks yet. Click the extension on an AO3 page to import its URL.'],
 run:['排队或处理中','Queued / running'],paused:['已暂停','Paused'],cancelled:['已取消','Cancelled'],done:['完成','Done'],skip:['跳过','Skipped'],failed:['失败','Failed'],
 pause:['暂停','Pause'],resume:['继续','Resume'],retry:['重试失败项','Retry failed'],cancel:['取消任务','Cancel'],remove:['移除记录','Dismiss'],
 pages:['已读取页数','Pages read'],total:['已发现','Found'],wait:['下次请求','Next request'],items:['作品明细','Works'],pending:['待处理','Pending'],
 CHECK:['请在 AO3 检查登录、分级提示或人工验证，再点继续。','Check login, rating prompts or verification on AO3, then resume.'],
 EMPTY:['未识别到作品，请检查列表、筛选条件和登录状态。','No works found. Check filters and login.'],
 NETWORK:['连接失败或超时，请检查 VPN。','Connection failed or timed out. Check VPN.'],
 SAVE:['浏览器未完成保存','Save interrupted'],FORMAT:['作品没有所选格式，请换格式新建任务。','Format unavailable. Queue another format.'],
 NO_LINK:['未找到下载入口。请在作品正文页打开 Download 菜单，再点击扩展图标添加任务。','No download link. Open Download on the work and click the extension again.'],
 BAD_HTML:['返回的 HTML 未识别为作品，可能是登录页或验证页，已停止保存。','Unrecognized HTML. Check for login or verification.'],
 INVALID:['文件格式异常','Invalid file format'],
 429:['站点限流，请等待。','Rate limited. Please wait.'],DB:['本地存储失败，请检查空间。','Local storage error. Check disk space.'],
 URL:['请使用 archiveofourown.org 的 HTTPS 作品或列表链接。','Use an HTTPS archiveofourown.org work or listing URL.'],
 OFF:['后台连接失败，请重新打开扩展。','Cannot reach background. Reopen extension.']
}
const lang=Number(localStorage.lang||0)
const t=k=>dict[k]?.[lang]||k
document.documentElement.lang=lang?'en':'zh'
$('lang').textContent=lang?'中文':'English'
$('lang').onclick=()=>{localStorage.lang=1-lang;location.reload()}
document.querySelectorAll('[data-t]').forEach(e=>e.textContent=t(e.dataset.t))
$('url').value=decodeURIComponent(location.hash.slice(1))
const keyFromTab=location.hash.slice(1)
const visible=keyFromTab ? (await chrome.storage.session.get(keyFromTab))[keyFromTab] : null
if(visible) await chrome.storage.session.remove(keyFromTab)
if(visible?.links) {
  const options=[...$('format').options]
  const available=options.filter(o=>matchLink(visible.links,workId($('url').value),o.value))
  if(available.length) {
    $('format').value=available[0].value
    $('alert').textContent=(lang?'Detected on page · ':'本页检测到的格式 · ')+available.map(o=>o.textContent).join(' / ')
    $('url').oninput=()=>$('alert').textContent=''
  }
}
const send=async(op,data={})=>{
  await chrome.runtime.sendMessage({to:'worker',op:'open'})
  for(let n=0;n<10;n++) {
    const result=await chrome.runtime.sendMessage({to:'runner',op,...data}).catch(()=>undefined)
    if(result!==undefined) return result
    await new Promise(r=>setTimeout(r,150))
  }
  throw Error('OFF')
}
function node(parent,tag,text) {
  const e=document.createElement(tag)
  e.textContent=text||''
  parent.append(e)
  return e
}
function link(parent,url,text) {
  const a=node(parent,'a',text)
  a.href=url
  a.target='_blank'
  a.rel='noreferrer'
}
function render(j,until,expanded) {
  const card=node($('jobs'),'article')
  card.id=j.key
  const row=node(card,'div')
  row.className='row'
  node(row,'strong',(j.format||'epub').toUpperCase()+' · '+t(j.status))
  link(row,j.url,j.url.slice(origin.length).slice(0,85))
  const count=k=>j.items.filter(i=>i.result===k).length
  const bar=node(card,'progress')
  bar.max=j.items.length||1
  bar.value=j.items.filter(i=>i.result).length
  node(card,'p',[t('pages')+' '+j.pages.length,t('total')+' '+j.items.length,...['done','skip','failed'].map(k=>t(k)+' '+count(k))].join('   ·   '))
  if(j.error) {
    const p=node(card,'p',t(j.error)+' ')
    p.className='error'
    if(j.current) link(p,j.current,'AO3 ↗')
  }
  if(j.status==='run' && until>Date.now()) node(card,'p',t('wait')+' '+new Date(until).toLocaleString())
  const actions=node(card,'div')
  actions.className='row'
  function action(op) {
    node(actions,'button',t(op)).onclick=()=>change(op,{key:j.key})
  }
  if(j.status==='run') action('pause')
  if(j.status==='paused') action('resume')
  if(['run','paused'].includes(j.status)) action('cancel')
  if(j.status!=='run') {
    if(count('failed') && j.status!=='cancelled') action('retry')
    action('remove')
  }
  const d=node(card,'details')
  node(d,'summary',t('items'))
  d.open=expanded.has(j.key)
  for(const i of j.items) {
    const p=node(d,'p',t(i.result||'pending')+' '+t(i.error||'')+' · ')
    link(p,origin+'/works/'+i.id,i.title)
  }
  d.scrollTop=expanded.get(j.key)||0
}
let last=''
async function refresh() {
  try {
    const data=await send('list')
    const key=JSON.stringify(data)
    if(last===key) return
    const expanded=new Map([...document.querySelectorAll('details[open]')].map(d=>[d.parentNode.id,d.scrollTop]))
    $('jobs').replaceChildren()
    if(!data.jobs.length) $('jobs').textContent=t('empty')
    data.jobs.forEach(j=>render(j,data.until,expanded))
    last=key
  } catch { $('alert').textContent=t('OFF') }
}
async function change(op,data) {
  try {
    if(!await send(op,data)) throw Error()
    $('alert').textContent=''
    await refresh()
  } catch { $('alert').textContent=t('OFF') }
}
document.querySelector('form').onsubmit=e=>{
  e.preventDefault()
  try {
    const url=source($('url').value)
    change('add',{url,format:$('format').value,visible:encodeURIComponent(url)===keyFromTab ? visible : null,all:$('all').value==='yes',mode:$('mode').value,naming:$('naming').value})
  } catch { $('alert').textContent=t('URL') }
}
refresh()
setInterval(refresh,1800)

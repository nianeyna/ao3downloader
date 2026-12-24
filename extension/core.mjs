export const origin = 'https://archiveofourown.org'
export function safe(value, base = origin) {
  const u = new URL(value, base)
  if (u.origin !== origin || u.username || u.password) throw Error('URL')
  u.hash = ''
  return u.href
}
export function workId(url) {
  return new URL(url).pathname.match(/(?:^|\/)works\/(\d+)(?:\/|$)/)?.[1]
}
export function source(value) {
  const url = safe(value)
  const id = workId(url)
  if (id) return origin + '/works/' + id
  if (!/\/(works|bookmarks|series\/\d+)(\/search)?\/?$/.test(new URL(url).pathname)) throw Error('URL')
  return url
}
export function listing(doc, base) {
  const items = new Map()
  for (const a of doc.querySelectorAll('li.blurb h4.heading a[href*="/works/"]')) {
    const id = workId(safe(a.getAttribute('href'), base))
    if (!id) continue
    const row = a.closest('li.blurb')
    const date = row.querySelector('.datetime')?.textContent.trim()
    const stats = ['chapters','words'].map(k => row.querySelector('dd.'+k)?.textContent.trim())
    items.set(id, {id, title:a.textContent.trim(), stamp:date ? [date,...stats].join('|') : ''})
  }
  const next = doc.querySelector('ol.pagination li.next a, ol.pagination a[rel~="next"]')
  return {items:[...items.values()], next:next ? safe(next.getAttribute('href'),base) : ''}
}
export const formats=['html','epub','pdf','mobi','azw3']
export function matchLink(links,id,format) {
  if (!formats.includes(format)) return
  for(const href of links || []) {
    try {
      const url=safe(href,origin+'/works/'+id)
      const path=new URL(url).pathname.toLowerCase()
      if(path.startsWith('/downloads/'+id+'/') && path.endsWith('.'+format)) return url
    } catch { /* Ignore external links. */ }
  }
}
export function details(doc, id, format='epub') {
  const links=[...doc.querySelectorAll('a[href*="/downloads/"]')].map(a=>a.getAttribute('href'))
  const url=matchLink(links,id,format)
  if(!url) throw Error(links.some(x=>formats.some(f=>matchLink([x],id,f))) ? 'FORMAT' : 'NO_LINK')
  return {url, title:doc.querySelector('h2.title')?.textContent.trim() || id,
    author:doc.querySelector('h3.byline a[rel="author"]')?.textContent.trim() || 'Anonymous'}
}
function clean(s) {
  const name = Array.from(s.replace(/[\\/:*?"<>|\x00-\x1f~]/g,'_').trim()).slice(0,45).join('').replace(/[. ]+$/,'')
  return !name || /^(con|prn|aux|nul|com\d|lpt\d)(\.|$)/i.test(name) ? '_'+name : name
}
export function filename(item, mode, format='epub') {
  if(!formats.includes(format)) throw Error('FORMAT')
  const ext='.'+format
  const leaf = clean(item.title)+' ['+item.id+']'+ext
  return 'AO3/'+(mode==='folder' ? clean(item.author)+'/'+leaf : mode==='title' ? leaf : item.id+ext)
}
export function delay(header, now=Date.now()) {
  const ms = /^\d+$/.test(header) ? Number(header)*1000 : Date.parse(header)-now
  return Number.isFinite(ms) && ms>0 ? ms : 300000
}
export function valid(bytes,format='epub') {
  if(format==='html') {
    const html=new TextDecoder().decode(bytes)
    return /<(?:div|section|main)\b[^>]*\bid=["'](?:chapters|preface)["']/i.test(html) &&
      !/id=["'](?:challenge-form|challenge-stage|new_user|outer)["']/i.test(html)
  }
  if(format==='pdf') return new TextDecoder().decode(bytes.slice(0,5))==='%PDF-'
  if(['mobi','azw3'].includes(format)) return new TextDecoder().decode(bytes.slice(60,68))==='BOOKMOBI'
  const head = new TextDecoder().decode(bytes.slice(0,128))
  return head.startsWith('PK\x03\x04') && head.includes('mimetype') && head.includes('application/epub+zip')
}
export function skip(old, item, mode) {
  return !!old && (mode==='skip' || (mode==='update' && !!item.stamp && old.stamp===item.stamp))
}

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
export function details(doc, id) {
  const link = [...doc.querySelectorAll('li.download a[href]')].find(a => a.textContent.trim()==='EPUB')
  if (!link) throw Error('CHECK')
  const url = safe(link.getAttribute('href'),origin+'/works/'+id)
  if (!new URL(url).pathname.startsWith('/downloads/'+id+'/')) throw Error('EPUB')
  return {url, title:doc.querySelector('h2.title')?.textContent.trim() || id,
    author:doc.querySelector('h3.byline a[rel="author"]')?.textContent.trim() || 'Anonymous'}
}
function clean(s) {
  const name = Array.from(s.replace(/[\\/:*?"<>|\x00-\x1f~]/g,'_').trim()).slice(0,45).join('').replace(/[. ]+$/,'')
  return !name || /^(con|prn|aux|nul|com\d|lpt\d)(\.|$)/i.test(name) ? '_'+name : name
}
export function filename(item, mode) {
  const leaf = clean(item.title)+' ['+item.id+'].epub'
  return 'AO3/'+(mode==='folder' ? clean(item.author)+'/'+leaf : mode==='title' ? leaf : item.id+'.epub')
}
export function delay(header, now=Date.now()) {
  const ms = /^\d+$/.test(header) ? Number(header)*1000 : Date.parse(header)-now
  return Number.isFinite(ms) && ms>0 ? ms : 300000
}
export function valid(bytes) {
  const head = new TextDecoder().decode(bytes.slice(0,128))
  return head.startsWith('PK\x03\x04') && head.includes('mimetype') && head.includes('application/epub+zip')
}
export function skip(old, item, mode) {
  return !!old && (mode==='skip' || (mode==='update' && !!item.stamp && old.stamp===item.stamp))
}

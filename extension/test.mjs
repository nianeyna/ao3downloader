import test from 'node:test'
import assert from 'node:assert/strict'
import {source,origin,skip,valid,delay,filename,listing,details} from './core.mjs'
test('reject foreign origins, http and credentials',()=>{
  for(const url of ['http://archiveofourown.org/works/1','https://evil.org/works/1','https://x@archiveofourown.org/works/1']) assert.throws(()=>source(url))
})
test('chapter to work',()=>assert.equal(source(origin+'/works/12/chapters/3#x'),origin+'/works/12'))
test('preserve filters',()=>{
  for(const s of ['/users/a/works?fandom_id=43','/tags/x/works?page=3','/users/a/bookmarks','/works/search?q=a','/series/15']) assert.equal(source(origin+s),origin+s)
})
test('deduplicate works and follow pagination',()=>{
  const anchor={getAttribute:()=>'/works/42',textContent:'Title',closest:()=>({querySelector:()=>null})}
  const doc={querySelectorAll:()=>[anchor,anchor],querySelector:()=>({getAttribute:()=>'?page=2'})}
  const page=listing(doc,origin+'/works')
  assert.equal(page.items.length,1)
  assert.equal(page.next,origin+'/works?page=2')
})
test('download must match work',()=>{
  const doc={querySelectorAll:()=>[{textContent:'EPUB',getAttribute:()=>'/downloads/1/example.epub'}],querySelector:()=>null}
  assert.throws(()=>details(doc,'2'))
  assert.equal(details(doc,'1').url,origin+'/downloads/1/example.epub')
})
test('protect paths',()=>assert.equal(filename({id:'12',author:'CON',title:'a/b'},'folder'),'AO3/_CON/a_b [12].epub'))
test('incremental and forced download',()=>{
  const a={stamp:'one'}
  assert.ok(skip(a,a,'update'))
  assert.ok(!skip(a,{stamp:'two'},'update'))
  assert.ok(!skip(a,a,'force'))
  assert.ok(skip(a,{},'skip'))
})
test('retry-after seconds, date and missing header',()=>{
  assert.equal(delay('8'),8000)
  assert.equal(delay(null),300000)
  assert.equal(delay(new Date(9000).toUTCString(),0),9000)
})
test('reject HTML responses',()=>{
  assert.ok(!valid(Buffer.from('<html>login</html>')))
  assert.ok(valid(Buffer.from('PK\x03\x04mimetypeapplication/epub+zip')))
})
test('HTML-only work with query and a missing EPUB option',()=>{
  const doc={querySelectorAll:()=>[{getAttribute:()=>'/downloads/33539260/title.html?updated_at=7'}],querySelector:()=>null}
  assert.match(details(doc,'33539260','html').url,/title\.html\?updated_at=7$/)
  assert.throws(()=>details(doc,'33539260','epub'),/FORMAT/)
  assert.equal(filename({id:'17',title:'A'},'id','html'),'AO3/17.html')
})
test('distinguish HTML export from login and verification',()=>{
  assert.ok(valid(Buffer.from('<html><div id="preface">Work</div></html>'),'html'))
  assert.ok(!valid(Buffer.from('<form id="new_user">'),'html'))
  assert.ok(!valid(Buffer.from('<div id="challenge-stage"></div>'),'html'))
})
test('PDF and Kindle headers',()=>{
  assert.ok(valid(Buffer.from('%PDF-1.4'),'pdf'))
  for(const f of ['mobi','azw3']) assert.ok(valid(Buffer.from(' '.repeat(60)+'BOOKMOBI'),f))
})

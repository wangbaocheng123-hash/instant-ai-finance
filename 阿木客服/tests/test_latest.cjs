// All DOM and route data are synthetic. No navigation or platform calls.
const assert=require('node:assert/strict')
const fs=require('node:fs')
const {JSDOM}=require('jsdom')
const home='https://www.douyin.com/user/self'
const work='https://www.douyin.com/video/123450003'
const src=fs.readFileSync(require.resolve('../app/worker.js'),'utf8')
const discover=src.slice(src.indexOf('function amuDiscover('),src.indexOf('async function collectLatest('))
const scan=fs.readFileSync(require.resolve('../app/scan.js'),'utf8')
function page(url,html) {
  const {window:w}=new JSDOM('<body>'+html+'</body>',{url,runScripts:'outside-only'})
  const proto=w.HTMLElement.prototype
  Object.defineProperty(proto,'innerText',{get(){return this.textContent}})
  proto.getClientRects=function(){return this.hidden?[]:[{}]}
  return w
}
const card=(id,pin=false)=>`<li><a href="/video/12345000${id}"><img alt="木作：作品${id}">${pin?'<span aria-label="Tag: 置顶">置顶</span>':''}<p>样本${id}</p></a></li>`
const w=page(home,`<div data-e2e="user-info"><h1>木作</h1>\n抖音号：ac_test\n</div>
<div role="tab" aria-selected="true">作品 6</div>
<section>作品 私密作品 合集 <input placeholder="搜索你发布的作品">日期筛选
<div data-e2e="user-post-list"><ul data-e2e="scroll-list">${[1,2,3,4,5,6].map(i=>card(i,i<3)).join('')}</ul></div></section>
<ul>${card(7)}</ul>`)
const probe=w.eval('('+discover+')')
const check=()=>JSON.parse(JSON.stringify(probe({step:'home',url:home})))
const profile=check()
assert.equal(profile.owner,'ac_test')
assert.equal(profile.name,'木作')
assert.deepEqual(profile.candidates.map(c=>[c.url.slice(-1),c.pin]),[['1',true],['2',true],['3',false],['4',false]])
const doc=w.document
doc.querySelector('input').value='筛选'
assert.equal(check().status,'uncertain')
doc.querySelector('input').value=''
doc.querySelector('[role=tab]').textContent='私密作品'
assert.equal(check().status,'uncertain')
doc.querySelector('[role=tab]').textContent='作品 6'
doc.body.insertAdjacentHTML('afterbegin','<div id="captcha_container">请完成验证</div>')
assert.equal(check().status,'login')
doc.querySelector('#captcha_container').remove()
doc.querySelector('ul').firstChild.remove()
doc.querySelector('ul').insertAdjacentHTML('afterbegin',card(8,true))
assert.equal(check().candidates[0].url.slice(-1),'8')
doc.querySelector('ul').firstChild.querySelector('a').href='https://example.org/video/123450001'
assert.equal(check().status,'uncertain')
w.close()
const v=page(work,`<div data-e2e="detail-video-info"><span data-e2e="detail-video-publish-time">发布时间：2026-01-19 09:15</span></div>
<div data-e2e="user-info"><a href="/user/demo">木作</a></div>
<div data-e2e="feed-comment-icon">0</div><section><div data-e2e="comment-list">暂无评论</div></section>
<footer>发布时间：2030-01-01 00:00</footer>`)
const pub=v.eval('('+discover+')')({url:work,step:'check'})
assert.equal(pub.published,'2026-01-19 09:15')
const route={step:'read',url:work,name:pub.name,published:pub.published}
const read=v.eval('('+scan+')')
let result=read({platform:'dy',item:'123450003'},{route,skip:-2})
assert.equal(result.status,'reading')
assert.equal(result.published,route.published)
assert.equal(result.ownerName,'木作')
assert.equal(result.total,0)
assert.equal(result.empty,true)
v.document.querySelector('a').textContent='其他作者'
assert.equal(read({platform:'dy',item:'123450003'},{route,skip:-2}).status,'other')
v.close()
console.log('Latest profile, pinned posts, filters, verification, author and time assertions passed')

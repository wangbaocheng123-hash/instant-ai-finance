// Run the exact standalone function injected into the creator work list.
// These in-memory fixtures use only synthetic account-free markup.
const assert=require('node:assert/strict'),fs=require('node:fs')
const {JSDOM}=require('jsdom')
const source=fs.readFileSync(require.resolve('../app/worker.js'),'utf8')
const start=source.indexOf('function amuWxvCatalog('),end=source.indexOf('// END_AMU_WXV_CATALOG',start)
assert(start>=0&&end>start)
const origin='https://channels.weixin.qq.com'
const home=origin+'/platform', list=home+'/post/list'
const {window:w}=new JSDOM('<body></body>',{url:home,runScripts:'outside-only'})
const doc=w.document,proto=w.HTMLElement.prototype
Object.defineProperty(proto,'innerText',{get(){return this.textContent}})
proto.getClientRects=function(){return this.closest('[hidden]')?[]:[{}]}
let center,blocked=false
proto.scrollIntoView=function(){center=this}
doc.elementFromPoint=()=>blocked?doc.body:center
const clicks=[]
doc.addEventListener('click',e=>{e.preventDefault();clicks.push(e.target.textContent)})
const read=w.eval('('+source.slice(start,end)+')')
const scan=(state={})=>JSON.parse(JSON.stringify(read(state)))
const load=(html,url=list)=>{w.history.replaceState(null,'',url);doc.body.innerHTML=html}
const nav='<a href="/platform/post/list">内容管理</a>'
load(nav,home)
const moved=scan()
assert.equal(moved.status,'loading')
assert.equal(moved.navigation,'works')
assert.equal(scan({navigation:['works']}).status,'loading')
assert.deepEqual(clicks,['内容管理'])
for(const href of ['/platform/post/create','/platform/post/list?action=delete','https://example.org/platform/post/list','javascript:void(0)']){
  load('<a href="'+href+'">作品管理</a>',home)
  assert.notEqual(scan().navigation,'works')
}
load('<div role="tab">已发布</div>')
assert.equal(scan().navigation,'published')
assert.equal(scan({navigation:['published']}).status,'loading')
assert.deepEqual(clicks,['内容管理','已发布'])
const tab='<div role="tab" aria-selected="true">已发表</div>'
const entry=(id,title,when,extra='')=>'<article class="feed-item" '+(id?'data-object-id="'+id+'"':'')+'><div class="feed-title">'+title+'</div><span class="publish-time">'+when+'</span>'+extra+'<button>删除</button></article>'
const older=entry('123','老作品','2024年1月2日 12:00','<span class="tag">置顶</span><a href="/web/pages/feed?feedId=123&private=test">作品详情</a>')
const latest=entry('10000000000000000001','新作品','2026-12-21 12:55:03','<button type="button">查看评论</button>')
const other=entry('','第三个作品','2026/01/02 09:30','<span class="comment-count">23</span>')
const pending=entry('12','未发表作品','2026-12-31 08:45','<b class="status">审核中</b>')
const fixture=tab+older+pending+latest+other+'<section hidden>'+latest+'</section>'
load(fixture)
const catalog=scan()
assert.equal(catalog.status,'catalog')
assert.equal(catalog.canLatest,true)
assert.deepEqual(catalog.notes.map(n=>n.title),['老作品','新作品','第三个作品'])
assert.equal(catalog.notes[0].url,origin+'/web/pages/feed?feedId=123')
assert.doesNotMatch(JSON.stringify(catalog),/private=test/)
assert.equal(catalog.notes[1].published,'2026-12-21 12:55:03')
assert.equal(catalog.notes[1].item,'10000000000000000001')
assert.equal(catalog.notes[2].item,'')
assert.equal(catalog.notes[0].idField,undefined)
assert.equal(catalog.notes[1].idField,undefined)
const select=(n=1,cat=catalog)=>({notes:cat.notes.map(({item,published,title})=>({item,published,title})),open:cat.notes[n]})
assert.equal(scan(select()).status,'opening')
assert.equal(scan(select(2)).status,'opening')
assert.deepEqual(clicks,['内容管理','已发布','查看评论','23'])
const reached=clicks.length
blocked=true
assert.equal(scan(select()).status,'noDetail')
blocked=false
load(fixture.replace('新作品','修改后作品'))
assert.equal(scan(select()).status,'changed')
load(tab+latest+older+other)
assert.equal(scan(select()).status,'changed')
for(const extra of ['<div class="pagination"><span class="active">2</span></div>','<input type="search" value="模拟">','<span class="sort-label">按点赞排序</span>']){
  load(fixture+extra)
  assert.equal(scan().canLatest,false)
}
load(fixture,list+'?page=3')
assert.equal(scan().canLatest,false)
for(const when of ['2026-02-30 12:00','昨天','2026-01-02 09:30']){
  load(fixture.replace('2026-12-21 12:55:03',when))
  assert.equal(scan().canLatest,false)
}
for(const status of ['草稿','已下架','未通过','定时发布','仅自己可见','审核中','未发表']){
  load(fixture.replace('审核中',status))
  assert.deepEqual(scan().notes,catalog.notes)
}
for(const extra of ['<button type="submit">查看评论</button>','<button>发表评论</button>','<button>评论</button>','<button>回复</button>','<a href="/platform/post/edit">视频详情</a>','<form><button>查看评论</button></form>','<a href="https://example.org">评论</a>','<a href="/web/pages/feed?objectId=2&feedId=1">作品详情</a>']){
  load(tab+entry('1','作品','2026-01-01 01:00',extra))
  const c=scan()
  if(c.status==='catalog')assert.equal(scan(select(0,c)).status,'noDetail')
}
load(fixture+'<div role="dialog">微信扫码登录</div>')
assert.equal(scan().status,'login')
load(fixture+'<div role="alert">没有权限</div>')
assert.equal(scan().status,'restricted')
load(fixture,home+'/post/create')
assert.equal(scan().status,'wrongPage')
assert.equal(clicks.length,reached)
load('<table><thead><tr><th>视频标题</th><th>发表时间</th><th>状态</th><th>评论数</th></tr></thead><tbody>'+
 '<tr data-feed-id="202"><td>表格作品</td><td>2026-02-01 09:57</td><td>已发表</td><td><button type="button">3</button></td></tr>'+
 '<tr><td>存稿</td><td>2026-12-15 14:00</td><td>草稿</td><td>0</td></tr></tbody></table>')
const table=scan()
assert.equal(table.canLatest,true)
assert.equal(table.notes.length,1)
assert.equal(table.notes[0].title,'表格作品')
assert.equal(scan(select(0,table)).status,'opening')
assert.equal(clicks.at(-1),'3')
load(tab+entry('12','编号测试','2025-01-01 10:00')+entry('13','另一条','2024-01-01 08:30').replace('data-object-id','data-feed-id'))
assert.deepEqual(scan().notes.map(n=>n.idField),['objectId','feedId'])
w.close()
console.log('WeChat Channels creator fixtures: navigation, publication, pinning, filters, stale selections, detail actions and gates passed')

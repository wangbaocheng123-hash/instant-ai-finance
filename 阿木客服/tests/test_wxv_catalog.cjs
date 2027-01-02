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
// The creator homepage may render a recent videos tab with no management
// link, no work ID, no named card classes and an adjacent posts tab.
const photo=(title,date,metric,extra='')=>'<div class="entry-x"><img alt="封面"><div><div>'+title+
  '</div><div>'+date+'<span>已声明原创</span></div>'+extra+
  '<div><span>678</span><span>32</span>'+metric+'<span>74</span><span>31</span></div></div></div>'
const newest=photo('新样例','2026年09月03日 08:02','<button aria-label="评论数">0</button>')
const previous=photo('旧样例','2026年08月15日 19:04','<button><i class="icon-comment"></i>49</button>')
const section=(rows,active='class="active"',post='')=>
  '<section>昨日数据 <div class="comment-count">新增评论 28</div><select><option>其他</option></select></section>'+
  '<section><header><span '+active+'>最近视频</span><span '+post+'>最近图文</span><button>发表视频</button></header>'+
  '<div>'+rows+'</div></section>'
const dashboard=section(newest+previous)
const pick=(c,i=0)=>({open:c.notes[i],notes:c.notes})
load(dashboard,home)
const recent=scan()
assert.equal(recent.status,'catalog')
assert.equal(recent.canLatest,true)
assert.deepEqual(recent.notes.map(n=>[n.title,n.published,n.source,n.commentCount]),
  [['新样例','2026-09-03 08:02','recent',0],['旧样例','2026-08-15 19:04','recent',49]])
assert.equal(scan(pick(recent,1)).status,'opening')
assert.equal(clicks.at(-1),'49')
load(dashboard.replace('旧样例','已更换'),home)
assert.equal(scan(pick(recent,1)).status,'changed')
load(section(previous+newest),home)
assert.equal(scan().canLatest,false)
load(section(newest.replace('2026年09月03日 08:02','')+previous),home)
assert.equal(scan().canLatest,false)
load(section(newest.replace('2026年09月03日 08:02','昨天')+previous),home)
assert.equal(scan().canLatest,false)
load(section(newest.replace('已声明原创','审核中')+previous),home)
assert.deepEqual(scan().notes.map(n=>n.title),['旧样例'])
load(section(previous,'','class="selected"'),home)
assert.equal(scan().navigation,'recent')
assert.equal(clicks.at(-1),'最近视频')
assert.equal(scan({navigation:['recent']}).status,'loading')
load(section(previous,'',''),home)
assert.equal(scan({navigation:['recent']}).status,'catalog')
load(section(''),home)
assert.equal(scan().step,'recentCards')
load(dashboard+'<div class="login-mask">登录</div>',home)
assert.equal(scan().status,'login')
load(dashboard+'<div role="alert">访问受限</div>',home)
assert.equal(scan().status,'restricted')
const fixed=clicks.length
for(const stat of ['<span>42</span>','<button>42</button>','<button aria-label="分享"><i class="icon-comment"></i>42</button>',
  '<button aria-label="点赞"><span class="comment-count">42</span></button>',
  '<button form="outside" aria-label="评论数">42</button>','<button type="submit" aria-label="评论数">42</button>',
  '<button aria-label="发表视频">42</button>','<a class="comment-count" href="/platform/post/edit">42</a>']){
  load(section(photo('测试视频','2026年8月14日 13:00',stat)),home)
  const c=scan()
  assert.equal(c.notes[0].action,'wait',stat)
  assert.deepEqual(scan(pick(c)),{status:'opening',step:'manual'})
}
assert.equal(clicks.length,fixed)
load(section(photo('<a href="/platform/post/detail">测试视频</a>','2026年8月14日 13:00','<span>2</span>')),home)
const linked=scan()
assert.equal(scan(pick(linked)).status,'opening')
assert.equal(clicks.at(-1),'测试视频')
// Synthetic home with a nested tab bar, similar titles and equal counts.
// The fourth card must be targeted by its identity, never its counter.
const titles=['样例甲','样例乙','样例丙','折纸小船（二）','折纸小船']
const cards=titles.map((title,i)=>photo(title,'2026年08月'+(25-i)+'日 10:00',
  '<button type="button" data-index="'+i+'" aria-label="评论数">'+[0,22,3,1,1][i]+'</button>')).join('')
const tabbed=(rows,video='最近视频',posts='最近图文',which='video')=>
  '<section><nav><button type="button" role="tab" '+(which==='video'?'aria-selected="true"':'')+'>'+video+'</button>'+
  '<button type="button" role="tab" '+(which==='posts'?'aria-selected="true"':'')+'>'+posts+'</button></nav>'+
  '<div>'+rows+'</div></section>'
const listHome=home+'/home'
const assertRecent=(expected=titles)=>{
  const c=scan()
  assert.equal(c.status,'catalog')
  assert.equal(c.canLatest,true)
  assert.deepEqual(c.notes.map(n=>n.title),expected)
  return c
}
const bar=tabbed(cards)
// Split label, nonsemantic containers and a decorative icon in the ID line.
// A hidden, masked or ambiguous ID may not establish account ownership.
const identity=prefix=>{
  load(prefix+bar,home)
  return scan({identity:true})
}
assert.equal(identity('<div>示例资料<em>视频号 I\u200bD ：</em><span>Mock_52-abc</span><i>\ue030</i>视频 16 关注者 81</div>').channel,'Mock_52-abc')
assert.equal(identity('<dl><dt>视频号ID</dt><dd>Test132</dd></dl>').channel,'Test132')
for(const bad of ['<span>视频号ID：Mock123…</span>','<section class="account-info">视频号 ID：<b hidden>Mock123</b></section>',
  '<aside class="nickname">视频号ID：Mock123</aside>','<div class="comment-item"><span>视频号ID：Mock123</span></div>',
  '<div>视频号 ID：Mock****</div>','<div>用户名 Mock123 视频 12 关注者 13</div>']){
  assert.equal(identity(bad).channel,'',bad)
}
assert.equal(identity('<div>视频号 ID：Mock123</div><div>视频号 ID：Other456</div>').status,'accountChanged')
load(bar,home)
const five=assertRecent()
assert.deepEqual(five.notes.map(n=>n.commentCount),[0,22,3,1,1])
const selectedCards=[]
doc.querySelectorAll('[data-index]').forEach(b=>b.addEventListener('click',()=>selectedCards.push(b.dataset.index)))
assert.equal(scan(pick(five,3)).status,'opening')
assert.deepEqual(selectedCards,['3'])
load(bar.replace('折纸小船（二）','折纸小船（三）'),home)
assert.equal(scan(pick(five,3)).status,'changed')
load('<ul><li>'+dashboard+'</li></ul>',home)
assertRecent(['新样例','旧样例'])
load(dashboard,listHome)
assertRecent(['新样例','旧样例'])
load(tabbed(cards,'最 近 视频 （5）','最近 图文 (2)'),home)
assertRecent()
load(section(cards.replace('样例甲','最近图文')),home)
assertRecent(['最近图文',...titles.slice(1)])
load('<div hidden>'+bar+'</div>'+dashboard,home)
assertRecent(['新样例','旧样例'])
const beforeTab=clicks.length
load(tabbed('')+'<section><h2>热门推荐</h2>'+cards+'</section>',home)
assert.equal(scan().step,'recentCards')
const controlled=tabbed('<div id="video" role="tabpanel"></div><div role="tabpanel" id="articles">'+cards+'</div>')
  .replace('aria-selected="true"','aria-selected="true" aria-controls="video"')
load(controlled,home)
assert.equal(scan().step,'recentCards')
load(controlled.replace('id="video" role="tabpanel">','id="video" role="tabpanel">'+newest),home)
assertRecent(['新样例'])
load('<section><div>最近视频</div><div>最近图文</div></section>',home)
assert.equal(scan().step,'recentLabels')
load(fixture+'<div class="badge-root"></div>')
doc.querySelector('.badge-root').attachShadow({mode:'open'}).innerHTML='<span>标识</span>'
assert.deepEqual(scan().notes,catalog.notes)
load('<div style="opacity:0">'+bar+'</div>'+dashboard,home)
assertRecent(['新样例','旧样例'])
load(bar+bar,home)
assert.notEqual(scan().status,'catalog')
assert.equal(clicks.length,beforeTab)
load(tabbed(cards,'最近视频','最近图文','posts'),home)
assert.equal(scan().navigation,'recent')
assert.notEqual(scan({navigation:['recent']}).status,'catalog')
assert.deepEqual(clicks.slice(beforeTab),['最近视频'])
load(tabbed(cards,'最近视频','最近图文',''),listHome)
assert.equal(scan().navigation,'recent')
assert.equal(scan({navigation:['recent']}).status,'catalog')
assert.deepEqual(clicks.slice(beforeTab),['最近视频','最近视频'])
for(const menu of ['<nav><button type="button">作品管理</button></nav>',
  '<div role="menu"><div role="menuitem"><span>作品管理</span></div></div>']){
  load(menu,home)
  const before=clicks.length
  const moved=scan()
  assert.ok(moved.navigation)
  scan({navigation:[moved.navigation]})
  assert.deepEqual(clicks.slice(before),['作品管理'])
}
const safeClicks=clicks.length
for(const unsafe of ['<div>作品管理</div>','<article><button type="button">作品管理</button></article>',
  '<nav><button disabled>作品管理</button></nav>','<nav><form><button>作品管理</button></form></nav>',
  '<nav><a href="https://example.org/platform/post/list">作品管理</a></nav>',
  '<div aria-hidden="true">'+bar+'</div>','<div hidden>'+bar+'</div>']){
  load(unsafe,home)
  assert.notEqual(scan().status,'catalog')
  assert.equal(clicks.length,safeClicks,unsafe)
}
// Only visible, accessible roots are eligible. No external resources
// are fetched. The frame document is supplied entirely in memory.
const shadow=(mode='open',hidden='')=>{
  load('<div id="host" '+hidden+'></div>',home)
  const root=doc.querySelector('#host').attachShadow({mode})
  root.innerHTML=bar
  root.elementFromPoint=()=>center
  return root
}
shadow('closed')
assert.notEqual(scan().status,'catalog')
shadow('open','hidden')
assert.notEqual(scan().status,'catalog')
const openRoot=shadow()
assertRecent()
openRoot.innerHTML+='<div role="alert">没有权限</div>'
assert.equal(scan().status,'restricted')
const frame=(src,attrs='')=>{
  load('<iframe '+attrs+'></iframe>',home)
  const el=doc.querySelector('iframe')
  el.setAttribute('src',src)
  const child=el.contentDocument,childProto=el.contentWindow.HTMLElement.prototype
  Object.defineProperty(childProto,'innerText',{get(){return this.textContent}})
  childProto.getClientRects=proto.getClientRects
  childProto.scrollIntoView=proto.scrollIntoView
  child.elementFromPoint=()=>center
  child.open()
  child.write('<body>'+bar+'</body>')
  child.close()
  child.addEventListener('click',e=>{e.preventDefault();clicks.push(e.target.textContent)})
  return child
}
frame(listHome,'hidden')
assert.notEqual(scan().status,'catalog')
frame('https://example.org/platform/home')
assert.notEqual(scan().status,'catalog')
for(const [src,attrs] of [['https://example.org/platform/home',''],[listHome,'sandbox'],[listHome,'srcdoc="x"']]){
  frame(src,attrs)
  // jsdom's built-in focus CSS reads contentDocument when computing
  // iframe styles. Isolate calls from the injected reader itself.
  const css=w.getComputedStyle
  w.getComputedStyle=el=>el.tagName==='IFRAME'?{display:'block',visibility:'visible',opacity:'1'}:css.call(w,el)
  let access=0
  Object.defineProperty(doc.querySelector('iframe'),'contentDocument',{get(){access++;return null}})
  const info=scan()
  w.getComputedStyle=css
  assert.equal(access,0)
  assert.equal(info.step,'frameUnavailable')
  assert.equal(info.diag.unreadable,1)
}
const inside=frame(listHome)
assertRecent()
doc.body.insertAdjacentHTML('afterbegin',bar)
assert.equal(scan().step,'multipleLists')
doc.querySelector('section').remove()
inside.body.innerHTML+='<div role="dialog">扫码登录</div>'
assert.equal(scan().status,'login')
assert.equal(clicks.length,safeClicks)
w.close()
console.log('WeChat Channels creator fixtures: navigation, publication, pinning, filters, stale selections, detail actions and gates passed')

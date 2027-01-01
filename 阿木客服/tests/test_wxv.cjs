// Synthetic public DOM shapes only. No real account, platform or network requests.
const assert=require('node:assert/strict')
const fs=require('node:fs')
const {JSDOM}=require('jsdom')
const source=fs.readFileSync(require.resolve('../app/scan.js'),'utf8')
const item='12345678912345678',job={platform:'wxv',item}
const url='https://channels.weixin.qq.com/web/pages/feed?objectId='+item
const {window:w}=new JSDOM('<title>模拟作品 - 微信视频号</title><body></body>',{url,runScripts:'outside-only'})
const doc=w.document, proto=w.HTMLElement.prototype
Object.defineProperty(proto,'innerText',{get(){return this.textContent}})
proto.getClientRects=function(){return this.closest('[hidden]')?[]:[this.getBoundingClientRect()]}
let center
proto.scrollIntoView=function(){center=this}
doc.elementFromPoint=()=>center
const read=w.eval('('+source+')')
const scan=p=>JSON.parse(JSON.stringify(read(job,{skip:-2,...p})))
const load=html=>doc.body.innerHTML=html
load('<video></video><div class="comment-count">0</div>')
assert.equal(scan().status,'loading')
load('<section class="comment-list"><div class="comment-title">共 0 条评论</div></section>')
assert.equal(scan().status,'loading')
load('<div class="login-mask">微信扫码登录</div>')
assert.equal(scan().status,'login')
load('<div class="comment-list"><div class="empty">暂无评论</div></div>')
assert.equal(scan().empty,true)
assert.equal(scan().total,0)
doc.querySelector('.comment-list').insertAdjacentHTML('afterbegin','<div class="comment-count">7</div>')
assert.equal(scan().status,'loading')
const html='<section class="comment-panel" data-feed-id="'+item+'">'+
 '<div class="comment-header">全部评论（3）</div><div class="comment-list">'+
 '<div class="comment-thread"><div class="comment-item" data-comment-id="head">'+
 '<span class="nickname" data-user-id="u1">甲</span><div class="comment-content">什么木头？<img alt="[笑]"><div hidden>秘密</div></div>'+
 '<span class="like-count">8</span><time>今天</time><button>回复</button></div>'+
 '<div class="reply-list"><div class="reply-item" data-comment-id="sub"><span class="user-name">乙</span>'+
 '<span class="author-tag">作者</span><div class="reply-content">核实中</div></div>'+
 '<button class="reply-more">展开 1 条回复</button><button>收起回复</button></div></div>'+
 '<div class="no-more">没有更多评论了</div></div></section>'
load(html)
let t=scan()
assert.equal(t.title,'模拟作品')
assert.equal(t.total,3)
assert.equal(t.invalid,0)
assert.equal(t.ended,true)
assert.equal(t.rows.length,2)
assert.deepEqual(t.rows[0],{key:'id:head',parent:'',uid:'u1',name:'甲',body:'什么木头？[笑]',mine:false,likes:8,published:'今天'})
assert.equal(t.rows[1].parent,'id:head')
assert.equal(t.rows[1].mine,true)
assert.deepEqual(t.groups,['id:head'])
assert.deepEqual(scan({known:['head']}).rows[0],{key:'id:head',uid:'u1',parent:'',known:true})
const clicks=[]
for(const b of doc.querySelectorAll('button'))b.onclick=()=>clicks.push(b.textContent)
const target={skip:0,target:'id:head'}
assert.equal(scan({...target,cooldown:true}).attempt,undefined)
assert.equal(scan({...target,target:'id:other'}).clicked,undefined)
assert.equal(scan(target).clicked,'id:head')
assert.deepEqual(clicks,['展开 1 条回复'])
doc.querySelector('.comment-header').textContent='评论 1.2万'
assert.equal(scan().total,null)
doc.querySelector('.comment-panel').dataset.feedId='999'
assert.equal(scan().status,'other')
load(html)
doc.querySelector('.comment-list').dataset.objectId='123'
assert.equal(scan().status,'other')
load(html)
doc.querySelector('.reply-item').dataset.parentId='wrong'
assert.equal(scan().invalid,1)
assert.equal(scan().rows.length,1)
load(html)
doc.querySelector('.comment-list').insertAdjacentHTML('beforeend','<span class="comment-count">2</span>')
assert.equal(scan().total,null)
load(html+html)
assert.equal(scan().status,'other')
load(html+'<div role="dialog">请完成安全验证</div>')
assert.equal(scan().status,'login')
load(html)
w.history.replaceState({},'',url+'&feedId='+item)
assert.equal(scan().status,'other')
w.history.replaceState({},'',url.replace('objectId','feedId'))
assert.equal(scan().rows.length,2)
w.history.replaceState({},'',url+'8')
assert.equal(scan().status,'other')

// Creator mode binds only to a single visible work and rechecks it on each
// pass. The probe deliberately never returns content or expands replies.
const portal='https://channels.weixin.qq.com/platform/post/list'
const route=s=>w.history.replaceState({},'',s)
const run=(args={},state={})=>JSON.parse(JSON.stringify(read({...job,creator:true,...args},{skip:-2,...state})))
const probe=(args={})=>run({probe:true,...args},target)
const confirmed={status:'bound',item}
const panel=html.replace(' data-feed-id="'+item+'"','')
const expected={item:'',expectedTitle:'样例作品'}
route(url)
load('<video></video>')
assert.deepEqual(probe(),{status:'loading'})
load(panel)
assert.deepEqual(probe(),confirmed)
route(portal)
load(html)
assert.equal(scan().status,'other') // Dashboard access is explicit.
center=null
assert.deepEqual(probe(),confirmed)
assert.equal(center,null)
assert.equal(run().rows.length,2)
assert.equal(probe(expected).status,'unbound')
assert.equal(run({item:''}).status,'other')
assert.equal(run({item:'111'}).status,'other')
load('<div data-feed-id="'+item+'" class="feed-list"><h1 class="feed-title">样例作品</h1>'+panel+'</div>')
assert.deepEqual(probe(),{status:'unbound'})
load('<div class="feed-detail" data-object-id="'+item+'"><h2 class="feed-title">样例作品</h2>'+panel+'</div>')
assert.deepEqual(probe(expected),confirmed)
assert.deepEqual(probe({...expected,expectedTitle:'另一个作品'}),{status:'other'})
assert.equal(probe({...expected,expectedTitle:''}).status,'unbound')
assert.equal(run().total,3)
doc.querySelector('.feed-detail').dataset.objectId='888'
assert.deepEqual(run(),{status:'other'})
doc.querySelector('.feed-detail').removeAttribute('data-object-id')
assert.deepEqual(run(),{status:'unbound'})
const detail='<dialog role="dialog"><a class="video-title" href="'+url+'">样例作品</a>'+panel+'</dialog>'
load(detail)
doc.querySelector('dialog').setAttribute('open','')
assert.deepEqual(probe(expected),confirmed)
doc.querySelector('dialog').insertAdjacentHTML('afterbegin','<a href="'+url+'9">另一条</a>')
assert.deepEqual(probe(),{status:'other'})
load('<div class="work-detail"><a href="'+url+'&feedId='+item+'">样例作品</a>'+panel+'</div>')
assert.equal(probe().status,'other')
load('<div class="work-detail"><a href="https://example.org/web/pages/feed?objectId='+item+'">其他站</a>'+panel+'</div>')
assert.equal(probe().status,'unbound')
load('<div class="work-detail"><div class="work-item"><a href="'+url+'">目录项</a></div>'+panel+'</div>')
assert.equal(probe().status,'unbound')
load(panel.replace('什么木头？','<a href="'+url+'">引用其他作品</a>'))
assert.equal(probe().status,'unbound')
load(html.replace('<span class="nickname"','<a class="feed-title" href="'+url+'8">其他作品</a><span class="nickname"'))
assert.equal(probe().status,'other')
route('/platform/post/create')
load(html)
assert.deepEqual(probe(),{status:'other'})
route(portal)
load('<div class="all-comments">'+html+'</div>')
assert.equal(probe().status,'unbound')
load('<div class="comment-container">'+html+html+'</div>')
assert.equal(probe().status,'other')
load('<div hidden>'+panel+'</div>'+html)
assert.deepEqual(probe(),confirmed)
load(html.replace('什么木头？','访问受限，请先登录'))
assert.equal(run().rows.length,2)
load(html+'<div class="risk-tip">访问受限</div>')
assert.deepEqual(probe(),{status:'restricted'})
load(html+'<div role="dialog">请扫码登录</div>')
assert.deepEqual(run(),{status:'login'})
load('<main>访问频繁，请稍后再试</main>')
assert.equal(probe().status,'restricted')
route(portal+'?feedId='+item)
load(panel)
assert.deepEqual(probe(),confirmed)
route(portal+'?feedId='+item+'&feedId='+item)
assert.equal(probe().status,'other')
route(portal+'?feedId=123')
load(html)
assert.equal(probe().status,'other')
route('/platform')
const counters='<div class="comment-container">0</div><div class="comment-container">99</div>'
load(counters)
assert.equal(probe(expected).status,'loading')
const drawer='<div class="comment-drawer"><a href="'+url+'">样例作品</a>'+panel+'</div>'
load(counters+drawer)
assert.deepEqual(probe(expected),confirmed)
assert.equal(run().rows.length,2)
assert.equal(probe({...expected,expectedTitle:'其他作品'}).status,'other')
load(counters+drawer+panel)
assert.equal(probe(expected).status,'other')
load(counters+drawer.replace(url,'/platform'))
assert.equal(probe(expected).status,'unbound')
route(portal)
for(const unsafe of ['<form><button>展开回复</button></form>','<button type="submit">展开回复</button>',
   '<button aria-label="发布回复">展开回复</button>','<span role="button"><button>展开回复</button></span>']){
  load(html.replace('<button class="reply-more">展开 1 条回复</button>',unsafe))
  for(const b of doc.querySelectorAll('button'))b.onclick=()=>clicks.push('unexpected')
  assert.equal(run({},target).clicked,undefined,unsafe)
}
assert.deepEqual(clicks,['展开 1 条回复'])

// Each injected read must resolve its own visible panel, including after
// navigation. All iframe documents below are separate offline jsdom objects.
const pinned={expectedTitle:expected.expectedTitle,requireTitle:true}
const mount=(node,markup=drawer,mode='open')=>{
  const host=node.ownerDocument.createElement('section')
  node.append(host)
  const shadow=host.attachShadow({mode})
  shadow.innerHTML=markup
  return {host,shadow}
}
route('/platform')
load(counters)
const first=mount(doc.body)
for(const path of ['/platform','/platform/home','/platform/index']){
  route(path)
  assert.deepEqual(probe(expected),confirmed)
  assert.equal(run(pinned).rows.length,2)
}
assert.equal(run({expectedTitle:'另一条'}).status,'other')
first.shadow.querySelector('a').textContent='已切换'
assert.deepEqual(run(pinned),{status:'other'})
first.shadow.querySelector('a').textContent='样例作品'
first.host.setAttribute('data-feed-id','111')
assert.deepEqual(probe(expected),{status:'other'})
first.host.removeAttribute('data-feed-id')
first.host.className='mixed-comments'
assert.deepEqual(probe(),{status:'unbound'})
first.host.className=''
first.host.style.opacity='0'
assert.equal(probe().status,'loading')
first.host.style.opacity='1'
const other=mount(doc.body,html)
assert.equal(probe().status,'other')
other.host.hidden=true
assert.deepEqual(probe(),confirmed)
doc.body.insertAdjacentHTML('beforeend',html)
assert.equal(probe().status,'other')
load('')
mount(doc.body,html,'closed')
assert.deepEqual(probe(),{status:'loading'})

const inner=new JSDOM('<body>'+drawer+'</body>',{url:portal,runScripts:'outside-only'}).window
Object.defineProperty(inner.HTMLElement.prototype,'innerText',{get(){return this.textContent}})
inner.HTMLElement.prototype.getClientRects=proto.getClientRects
inner.HTMLElement.prototype.scrollIntoView=proto.scrollIntoView
const child=inner.document
const embeddedClicks=[]
child.addEventListener('click',e=>embeddedClicks.push(e.target.textContent))
const frame=doc.createElement('iframe')
// jsdom's CSS :focus matcher itself reads contentDocument. Isolate our
// access counter from that internal query when checking frame visibility.
const css=w.getComputedStyle.bind(w)
w.getComputedStyle=e=>e===frame?frame.style:css(e)
let accesses=0, frameDoc=child
Object.defineProperty(frame,'contentDocument',{get(){accesses++;if(frameDoc===false)throw new Error('denied');return frameDoc}})
const frameSrc=(src=portal)=>{frame.src=src;accesses=0}
load('<div id="container"></div>')
const holder=doc.querySelector('#container')
holder.append(frame)
frameSrc()
assert.deepEqual(probe(expected),confirmed)
assert.equal(accesses,1)
const nested=run(pinned,target)
assert.equal(nested.total,3)
assert.equal(nested.rows.length,2)
assert.equal(nested.rows[1].parent,'id:head')
assert.equal(nested.rows[1].mine,true)
assert.equal(nested.attempt,'id:head')
assert.equal(nested.clicked,undefined)
assert.deepEqual(run(pinned,{known:['head']}).rows[0],{key:'id:head',uid:'u1',parent:'',known:true})
holder.className='all-comments'
assert.equal(probe().status,'unbound')
holder.className='comment-drawer'
holder.insertAdjacentHTML('afterbegin','<h2 class="work-title">另一条作品</h2>')
assert.deepEqual(run(pinned),{status:'other'})
holder.querySelector('h2').remove()
holder.className=''
holder.setAttribute('aria-hidden','true')
accesses=0
assert.equal(probe().status,'loading')
assert.equal(accesses,0)
holder.removeAttribute('aria-hidden')
holder.style.display='none'
assert.equal(probe().status,'loading')
assert.equal(accesses,0)
holder.style.display='block'
const outerNotice=doc.createElement('div')
outerNotice.className='login-mask'
doc.body.append(outerNotice)
assert.deepEqual(run(pinned),{status:'login'})
assert.equal(accesses,0)
outerNotice.remove()
for(const [src,status] of [['https://example.org/platform','loading'],['http://channels.weixin.qq.com/platform','loading'],
   ['/platform/post/create','other'],['/platform/private','other'],['/platform/login','login'],['/platform/verify','login'],
   ['/platform/index?feedId=888','other'],['/platform/home?action=edit','other'],['/platform/post/list?action=delete','other'],
   ['/platform/post/list?feedId=111','other'],['/web/pages/feed','other']]){
  frameSrc(src)
  assert.deepEqual(run(pinned),{status},src)
  assert.equal(accesses,0,src)
}
frameSrc()
for(const name of ['sandbox','srcdoc']){
  frame.setAttribute(name,'')
  assert.equal(probe().status,'loading')
  assert.equal(accesses,0)
  frame.removeAttribute(name)
}
frameDoc=null
assert.equal(probe().status,'loading')
frameDoc=false
assert.deepEqual(run(),{status:'restricted'})
frameDoc=child
assert.deepEqual(probe(expected),confirmed)
for(const path of ['/platform/home','/platform/index']){
  frameSrc(path)
  inner.history.replaceState({},'',path)
  child.body.innerHTML=counters+drawer
  assert.deepEqual(probe(expected),confirmed)
  assert.equal(run(pinned).rows.length,2)
}
frameSrc()
child.body.innerHTML=drawer
for(const [path,status] of [['/platform/upload','other'],['/platform/login','login'],[portal+'?objectId=888','other']]){
  inner.history.replaceState({},'',path)
  assert.deepEqual(run(pinned),{status})
}
inner.history.replaceState({},'',portal)
assert.equal(run(pinned).rows.length,2)
route('/platform/post/edit')
assert.deepEqual(run(pinned),{status:'other'})
route(portal+'?objectId=888')
assert.deepEqual(probe(expected),{status:'other'})
route(portal+'?objectId='+item)
child.body.innerHTML=panel
assert.equal(probe().status,'unbound') // Outer URL alone cannot bind a frame.
inner.history.replaceState({},'',url)
assert.deepEqual(probe(),confirmed)
assert.equal(run(pinned).status,'unbound')
child.body.innerHTML='<div role="alert">访问受限</div>'+html
assert.deepEqual(run(),{status:'restricted'})
child.body.innerHTML='<div class="verify-mask"></div>'+html
assert.deepEqual(probe(),{status:'login'})
child.body.innerHTML=''
const deeper=mount(child.body,drawer)
assert.deepEqual(probe(expected),confirmed)
assert.equal(run(pinned).rows.length,2)
deeper.shadow.querySelector('a').href=url+'9'
assert.deepEqual(run(pinned),{status:'other'})
deeper.shadow.innerHTML='<div role="alert">安全验证</div>'+drawer
assert.deepEqual(run(pinned),{status:'login'})
deeper.shadow.innerHTML=drawer
doc.body.insertAdjacentHTML('beforeend',html)
assert.deepEqual(run(),{status:'other'})
assert.deepEqual(embeddedClicks,[])
inner.close()
w.close()
console.log('WeChat Channels: feed, creator binding, same-origin frames, open shadow roots, gates, switches, replies and totals passed')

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
w.close()
console.log('WeChat Channels: scoped comment DOM, replies, gates, totals and unsupported players passed')

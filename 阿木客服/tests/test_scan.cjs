// Synthetic DOM only. No browser profile, platform request or customer data.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const {JSDOM} = require('jsdom')
const item = '12345678901'
const job = {platform:'dy',item}
const {window} = new JSDOM(`<body><section>
  <div class="comment-header-inner-container">全部评论</div>
  <div data-e2e="feed-comment-icon">6</div>
  <div data-e2e="comment-list"></div></section></body>`,
  {url:'https://www.douyin.com/video/'+item,runScripts:'outside-only'})
const doc = window.document
const list = doc.querySelector('[data-e2e=comment-list]')
const proto = window.HTMLElement.prototype
// JSDOM has no renderer. Supply geometry, scrolling and simplified innerText.
Object.defineProperty(proto,'innerText',{get(){return this.textContent}})
proto.getClientRects = function(){return this.hidden ? [] : [this.getBoundingClientRect()]}
proto.getBoundingClientRect = ()=>({left:10,top:10,width:56,height:24})
let center,blocked=false
proto.scrollIntoView = function(){center=this}
doc.elementFromPoint = ()=>blocked ? doc.body : center
function row(id){
  const r=doc.createElement('div')
  r.setAttribute('data-e2e','comment-item')
  r.innerHTML=`<div class="comment-item-info-wrap"><a href="/user/u">示例</a>
    <span data-e2e="video-comment-more"><i id="tooltip_100000000000000${id}"></i></span></div>
    <div>模拟评论${id}</div><div>今天</div>
    <div class="comment-item-stats-container"><button>回复</button></div>
    <div class="replyContainer"></div>`
  return r
}
const key=i=>'id:100000000000000'+i
const a=row(1), b=row(2)
list.append(a,b,'\n暂时没有更多评论')
const clicks=[]
function control(owner,label){
  const ctl=doc.createElement('button')
  ctl.className='comment-reply-expand-btn'
  ctl.innerHTML=`<div></div><div><span>${label}</span><span></span></div>`
  ctl.querySelector('span').addEventListener('click',()=>clicks.push(label))
  owner.querySelector('.replyContainer').append(ctl)
  return ctl
}
const first=control(a,'展开1条回复')
const second=control(b,'展开3条回复')
control(b,'收起回复')
control(b,'回复')
const read=window.eval('('+fs.readFileSync(require.resolve('../app/scan.js'),'utf8')+')')
const scan=opts=>JSON.parse(JSON.stringify(read(job,{skip:-1,...opts})))
let t=scan()
assert.equal(t.ended,true)
assert.equal(t.total,6)
assert.equal(t.invalid,0)
assert.deepEqual(t.groups,[key(1),key(2)])
assert.deepEqual(clicks,[])
const cached=scan({known:[key(1).slice(3)]})
assert.deepEqual(cached.rows[0],{key:key(1),parent:'',uid:'u',known:true})
assert.equal(cached.rows[1].body,'模拟评论2')
assert.deepEqual(cached.groups,[key(1),key(2)])
const target={skip:0,target:key(2)}
assert.equal(scan({...target,cooldown:true}).attempt,undefined)
blocked=true
assert.equal(scan(target).clicked,undefined)
blocked=false
first.disabled=true
assert.equal(scan({skip:0}).clicked,undefined)
assert.equal(scan({skip:1,target:key(99)}).clicked,undefined)
assert.deepEqual(clicks,[])
assert.equal(scan(target).clicked,key(2))
assert.deepEqual(clicks,['展开3条回复'])
second.replaceWith(row(3))
control(b,'展开更多')
t=scan(target)
assert.deepEqual(clicks,['展开3条回复','展开更多'])
assert.equal(t.rows.at(-1).parent,key(2))
assert.equal(t.rows.at(-1).key,key(3))
assert.equal(scan({skip:-2}).attempt,undefined)
assert.equal(read({...job,item:'9876543210'},target).status,'other')
assert.deepEqual(clicks,['展开3条回复','展开更多'])
window.close()
console.log('DOM assertions passed')

// Synthetic note detail with a stale background panel, a known main comment,
// one initially folded reply and a second main comment without a native ID.
{
  const note='abcdef1234567890abcdef01'
  const origin='https://www.xiaohongshu.com'
  const view=new JSDOM(`<title>旧页面 - 小红书</title>
    <div class="comments-container"><div class="total">共 99 条评论</div></div>
    <div class="note-detail-mask">
      <article id="noteContainer" data-note-id="${note}">
        <div id="detail-title">木作测试</div>
        <div class="comments-el"><div class="comments-container">
          <div class="total">共 3 条评论</div>
          <div class="list-container">
            <div class="parent-comment">
              <div id="comment-main1" class="comment-item">
                <div class="author-wrapper"><a class="name" href="/user/profile/a1?src=profile">小甲</a></div>
                <div class="content"><span>这是<img alt="[问]">什么木头？</span><span hidden>隐藏</span><span style="display:none">忽略</span><button>分享</button></div>
                <div class="info"><div class="date"><span>今天</span><span class="location">山东</span></div>
                  <div class="interactions"><div class="like-wrapper"><span class="count">1,000</span></div><button>回复</button></div>
                </div>
              </div>
              <div class="reply-container">
                <div class="show-more"><span>展开 1 条回复</span></div>
                <button>收起回复</button><button>回复</button>
              </div>
            </div>
            <div class="parent-comment"><div class="comment-item">
              <div class="author"><a href="/user/profile/a2"><span class="name">小乙</span></a></div>
              <div class="content">请先登录<br>评论 999</div>
            </div></div>
            <div class="comment-item" hidden></div>
            <div class="end-container">- THE END -</div>
          </div>
        </div></div>
      </article>
    </div>`,{url:origin+'/explore/'+note,runScripts:'outside-only'})
  const w=view.window,d=w.document,proto=w.HTMLElement.prototype
  Object.defineProperty(proto,'innerText',{get(){return this.textContent}})
  proto.getClientRects=function(){return this.hidden?[]:[{}]}
  let hit,actions=[]
  proto.scrollIntoView=function(){hit=this}
  d.elementFromPoint=()=>hit
  const reader=w.eval('('+fs.readFileSync(require.resolve('../app/scan.js'),'utf8')+')')
  const scanX=(opts={})=>JSON.parse(JSON.stringify(reader({platform:'xhs',item:note},{skip:-2,...opts})))
  const pick=s=>d.querySelector('#noteContainer '+s)
  const noteEl=d.getElementById('noteContainer')
  // A recommendation carousel can precede the actual detail heading.
  noteEl.insertAdjacentHTML('afterbegin','<aside><span class="note-title">相邻的推荐作品</span><div class="comment-total">共 27 条评论</div></aside>')
  d.querySelectorAll('button').forEach(b=>b.onclick=()=>actions.push(b.textContent))
  pick('.show-more').onclick=function(){
    actions.push('展开')
    this.outerHTML=`<div class="comment-item-sub" data-comment-id="sub1">
      <div class="author-wrapper"><a class="name" href="/user/profile/u3">木工</a><span class="tag">作者</span></div>
      <div class="content">模拟回答<img alt="[握手]"></div>
    </div>`
  }
  let first=scanX()
  assert.equal(first.total,3)
  assert.equal(first.title,'木作测试')
  assert.equal(first.ended,true)
  assert.equal(first.invalid,0)
  assert.equal(first.rows.length,2)
  assert.deepEqual(first.rows[0],{key:'id:main1',parent:'',name:'小甲',uid:'a1',body:'这是[问]什么木头？',published:'今天',mine:false,likes:1000})
  assert.equal(first.rows[1].body,'请先登录\n评论 999')
  assert.equal(first.rows[1].uid,'a2')
  assert.deepEqual(first.groups,['id:main1'])
  assert.deepEqual(actions,[])
  const go={skip:0,known:['main1'],target:'id:main1'}
  const step=scanX(go)
  assert.deepEqual(step.rows[0],{key:'id:main1',parent:'',uid:'a1',known:true})
  assert.equal(step.clicked,'id:main1')
  const last=scanX(go)
  assert.deepEqual(actions,['展开'])
  assert.deepEqual(last.rows[1],{key:'id:sub1',parent:'id:main1',name:'木工',uid:'u3',body:'模拟回答[握手]',published:'',mine:true,likes:0})
  assert.equal(last.rows[2].key,first.rows[1].key)
  assert.equal(last.more,0)
  pick('.reply-container').insertAdjacentHTML('beforeend','<a href="#danger" class="show-more">展开更多</a>')
  assert.equal(scanX(go).clicked,undefined)
  pick('a.show-more').remove()
  pick('.reply-container').insertAdjacentHTML('beforeend','<div class="show-more">展开更多</div>')
  assert.equal(scanX({...go,cooldown:true}).clicked,undefined)
  assert.equal(scanX(go).clicked,'id:main1')
  pick('.show-more').remove()
  for(const path of ['search_result/','discovery/item/','user/profile/owner/','explore/']){
    w.history.replaceState(null,'',origin+'/'+path+note.toUpperCase()+'/?from=test')
    assert.equal(scanX().rows.length,3)
  }
  w.history.replaceState(null,'',origin+'/explore/'+note+'a')
  assert.equal(scanX().status,'other')
  w.history.replaceState(null,'',origin+'/explore/'+note)
  noteEl.dataset.noteId='1234567890abcdef'
  assert.equal(scanX().status,'other')
  noteEl.dataset.noteId=note
  const extra=d.createElement('div')
  extra.className='comments-container'
  noteEl.append(extra)
  assert.equal(scanX().status,'loading')
  extra.className='captcha-container'
  assert.equal(scanX(go).status,'login')
  extra.className='login-mask'
  assert.equal(scanX(go).status,'login')
  extra.remove()
  assert.deepEqual(actions,['展开'])
  pick('.total').textContent='共 1.2 万条评论'
  assert.equal(scanX().total,null)
  pick('.total').textContent='评论（1,234）'
  assert.equal(scanX().total,1234)
  pick('.total').remove()
  assert.equal(scanX().total,null)
  pick('.comment-item').remove()
  assert.equal(scanX().invalid,1)
  const container=pick('.comments-container')
  container.innerHTML='<div class="new-heading">共 <span>1</span> 条评论</div>'+
    '<button><span>共 17 条评论</span></button><div hidden>共 18 条评论</div>'+
    '<div class="comment-item" id="comment-main4">'+
    '<div class="author"><a class="name" href="/user/profile/test4">访客</a></div>'+
    '<div class="content"><span class="total">共 29 条评论</span></div></div>'+
    '<div>共 30 条评论</div>'
  const single=scanX()
  assert.equal(single.title,'木作测试')
  assert.equal(single.total,1)
  assert.equal(single.rows.length,1)
  assert.equal(single.rows[0].body,'共 29 条评论')
  container.insertAdjacentHTML('afterbegin','<div class="total">共 2 条评论</div>')
  assert.equal(scanX().total,null)
  container.firstElementChild.remove()
  pick('.new-heading').textContent='共 1.2 万条评论'
  assert.equal(scanX().total,null)
  pick('.new-heading').remove()
  assert.equal(scanX().total,null)
  container.innerHTML='<div class="total">共 0 条评论</div>'
  assert.equal(scanX().status,'loading')
  container.innerHTML='<div class="empty">还没有评论哦</div>'
  assert.deepEqual([scanX().total,scanX().empty,scanX().ended],[0,true,true])
  container.innerHTML='<div>登录后可查看更多评论</div>'
  assert.equal(scanX().status,'login')
  pick('.comments-el').remove()
  assert.equal(scanX().status,'loading')
  w.close()
}
console.log('XHS note, parent replies, unique counts, visible controls and login checks passed')

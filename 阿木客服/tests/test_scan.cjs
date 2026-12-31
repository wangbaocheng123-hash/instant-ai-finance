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

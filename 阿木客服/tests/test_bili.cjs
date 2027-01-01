// Only synthetic video pages. Exercise the same injected function as Chrome.
const assert=require('node:assert/strict')
const fs=require('node:fs')
const {JSDOM}=require('jsdom')
const job={platform:'bili',item:'BV1xx411c7mD'}
const page='https://www.bilibili.com/video/'+job.item
const {window:w}=new JSDOM('<h1>示例</h1><div class="reply-item">不能混入推荐区</div><bili-comments></bili-comments>',
  {url:page+'/?p=1',runScripts:'outside-only'})
const doc=w.document,proto=w.HTMLElement.prototype
Object.defineProperty(proto,'innerText',{get(){return this.textContent}})
proto.getClientRects=function(){return this.hidden?[]:[this.getBoundingClientRect()]}
let last,blocked=false
proto.scrollIntoView=function(){last=this}
doc.elementFromPoint=()=>blocked?doc.body:last
const read=w.eval('('+fs.readFileSync(require.resolve('../app/scan.js'),'utf8')+')')
const scan=(state={})=>JSON.parse(JSON.stringify(read(job,state)))
function shadow(node,html){
  const s=node.attachShadow({mode:'open'})
  s.innerHTML=html
  return s
}
const root=shadow(doc.querySelector('bili-comments'),'<bili-comments-header-renderer></bili-comments-header-renderer><div id="feed"><bili-comment-thread-renderer></bili-comment-thread-renderer></div><div id="end">没有更多评论</div>')
const header=shadow(root.querySelector('bili-comments-header-renderer'),'<span id="count">2</span>')
const thread=shadow(root.querySelector('bili-comment-thread-renderer'),'<bili-comment-renderer data-reply-id="101"></bili-comment-renderer><bili-comment-replies-renderer></bili-comment-replies-renderer>')
const main=shadow(thread.querySelector('bili-comment-renderer'),'<bili-comment-user-info></bili-comment-user-info><div id="content"><bili-rich-text></bili-rich-text></div><bili-comment-action-buttons-renderer></bili-comment-action-buttons-renderer>')
shadow(main.querySelector('bili-comment-user-info'),'<a id="user-name" data-user-profile-id="12">测试用户</a>')
const content=shadow(main.querySelector('bili-rich-text'),'<span id="contents">请问木材<img alt="[星]"><span hidden>隐藏</span></span>')
shadow(main.querySelector('bili-comment-action-buttons-renderer'),'<span id="pubdate">昨天</span><span id="like"><span id="count">9</span></span><button>回复</button>')
const replies=shadow(thread.querySelector('bili-comment-replies-renderer'),'<div id="view-more"><bili-text-button></bili-text-button></div>')
const button=shadow(replies.querySelector('bili-text-button'),'<button>点击查看</button>').querySelector('button')
let clicks=0
button.onclick=()=>clicks++
const first=scan()
assert.equal(first.title,'示例')
assert.equal(first.total,2)
assert.equal(first.invalid,0)
assert.equal(first.ended,true)
assert.deepEqual(first.groups,['id:101'])
assert.deepEqual(first.rows,[{key:'id:101',parent:'',name:'测试用户',uid:'12',body:'请问木材[星]',published:'昨天',mine:false,likes:9}])
assert.equal(read({...job,item:'av11'},{}).status,'other')
const expand={skip:0,target:'id:101'}
blocked=true
assert.equal(scan(expand).clicked,undefined)
blocked=false
assert.equal(scan({...expand,cooldown:true}).attempt,undefined)
assert.equal(scan({...expand,target:'id:999'}).clicked,undefined)
assert.equal(clicks,0)
assert.equal(scan(expand).clicked,'id:101')
assert.equal(clicks,1)
// A reply action must never be selected.
button.textContent='回复'
assert.equal(scan(expand).more,0)
assert.equal(clicks,1)
replies.innerHTML='<bili-comment-reply-renderer data-rpid="102"></bili-comment-reply-renderer>'
shadow(replies.firstElementChild,'<span class="user-name">示例作者</span><i class="up-icon"></i><span id="content">示例回复</span>')
content.querySelector('#contents').remove()
const next=scan({known:['101']})
assert.deepEqual(next.rows[0],{key:'id:101',parent:'',uid:'12',known:true})
assert.equal(next.rows[1].parent,'id:101')
assert.equal(next.rows[1].mine,true)
assert.equal(next.rows[1].body,'示例回复')
header.querySelector('#count').textContent='1.2万'
assert.equal(scan().total,null)
doc.body.insertAdjacentHTML('beforeend','<div role="dialog">请先登录</div>')
assert.equal(scan().status,'login')
doc.body.innerHTML='<div id="comment"><span class="total-reply">2</span><div class="reply-list"><div class="reply-item"><div class="root-reply-container"><a class="user-name">甲</a><span class="reply-content">示例主评论</span></div><div class="sub-reply-container"><div class="sub-reply-item"><a class="sub-user-name">乙</a><span class="reply-content">示例子回复</span></div></div></div></div></div>'
const legacy=scan()
assert.equal(legacy.total,2)
assert.equal(legacy.rows.length,2)
assert.equal(legacy.rows[0].key,legacy.rows[1].parent)
assert.equal(legacy.rows[1].body,'示例子回复')
assert.deepEqual(scan().rows,legacy.rows)
doc.querySelector('.reply-list').innerHTML='<div class="empty">暂无评论</div>'
doc.querySelector('.total-reply').textContent='0'
assert.equal(scan().total,0)
assert.equal(scan().empty,true)
w.close()
console.log('Bilibili fixtures passed')

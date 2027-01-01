// The account-wide management address has no work id in its query.
// Fixtures are entirely synthetic. No requests are made.
const fs=require('node:fs'),assert=require('node:assert/strict'),{JSDOM}=require('jsdom')
const url='https://channels.weixin.qq.com/platform/interaction/comment?isImageMode=0'
const {window:w}=new JSDOM('<body></body>',{url,runScripts:'outside-only'})
const doc=w.document, proto=w.HTMLElement.prototype
Object.defineProperty(proto,'innerText',{get(){return this.textContent}})
proto.getClientRects=function(){return this.closest('[hidden]')?[]:[this.getBoundingClientRect()]}
proto.getBoundingClientRect=function(){return {left:this.className==='indent'?20:0}}
proto.scrollIntoView=function(){}
let clicks=0
doc.addEventListener('click',()=>clicks++)
const read=w.eval('('+fs.readFileSync(require.resolve('../app/scan.js'),'utf8')+')')
const job={platform:'wxv',creator:true,item:'',probe:true,expectedTitle:'手作（二）',expectedPublished:'2026-07-09 10:17'}
const card=(id,title='手作（二）',active=true)=>'<div class="'+(active?'selected':'normal')+'" '+(id?'data-object-id="'+id+'"':'')+'>'+
  '<img><div><div>'+title+'</div><div><span>2026/07/09 10:17</span><span><i></i>5</span></div></div></div>'
const shell=(content,rail=card('1212')+card('333','手作',false),id='')=>'<h1>评论管理</h1><main>'+
  '<section><div><span role="tab" aria-selected="true">视频</span><span>图文</span></div><div><span>全部视频</span>共100个</div><div>'+rail+'</div></section>'+
  '<section><div '+(id?'data-feed-id="'+id+'"':'')+'><img><div><div>手作（二）</div><span>2026年07月09日 10:17</span></div></div>'+content+'</section></main>'
const run=(html,extra={},state={})=>{
  doc.body.innerHTML=html
  return JSON.parse(JSON.stringify(read({...job,...extra},{skip:-2,...state})))
}
const bound={item:'1212',probe:false,requireTitle:true}
const base='<div><span>全部评论</span><button>评论权限</button><button>写评论</button></div>'
const content='<div class="comment-list"><div class="comment-item"><span class="nickname">甲</span><p class="comment-content">示例</p></div></div>'
const valid=shell(base+content)
const probe=run(valid)
assert.equal(probe.status,'bound',JSON.stringify(probe))
assert.equal(probe.managerCount,5)
assert.equal(probe.item,'1212')
assert.equal(probe.rows,undefined)
const inline=valid.replace('<span>2026/07/09 10:17</span>','2026/07/09 10:17 | ')
assert.equal(run(inline).item,'1212')
assert.equal(run(inline).managerCount,5)
assert.equal(run(valid.replace('data-object-id="1212"','').replace('<section><div ><img>','<section><header data-feed-id="1212"><div ><img>').replace('</span></div></div><div><span>全部评论','</span></div></div></header><div><span>全部评论')).item,'1212')
assert.equal(run(shell(base+content+content)).step,'managerSelect')
assert.equal(run(valid,bound).rows.length,1)
assert.equal(run(valid.replace('年07月09日','年07月08日')).step,'managerSelect')
assert.equal(run(valid.replace('年07月09日','年07月08日'),bound).status,'other')
assert.equal(run(valid.replace(/手作（二）/g,'手作')).step,'managerSelect')
assert.equal(run(valid.replace('class="normal"','class="active"')).step,'managerSelect')
assert.equal(run(valid.replace('全部评论','仅未回复')).step,'managerFilter')
assert.equal(run(valid.replace('全部视频','我的收藏')).step,'managerSelect')
assert.equal(run(valid,{creator:false,probe:false,item:'1212'}).status,'other')
assert.equal(run(shell(base,card('')+card('22','手作',false))).step,'managerId')
assert.equal(run(shell(base+content,card('')),bound).status,'other')
assert.equal(run(shell(base,card('')),{item:'1212'}).status,'bound')
assert.equal(run(shell(base,card('')+card('123','手作（二）',false))).step,'managerSelect')
assert.equal(run(shell(base,card('1212'),'123')).status,'other')
assert.equal(run(shell(base,card('').replace('<img>','<a href="/web/pages/feed?feedId=1212"><img></a>'))).item,'1212')
assert.equal(run(shell(base+content.replace('示例','<a href="/web/pages/feed?feedId=1212">示例</a>'),card(''))).step,'managerId')
assert.equal(run(valid+'<div class="login-mask">登录</div>').status,'login')
assert.equal(run(valid+'<div role="alert">无权访问</div>').status,'restricted')
assert.equal(run(valid+'<div aria-busy="true"></div>').step,'managerLoading')
for(const [path,status] of [['?isImageMode=0&action=delete','managerUnsupported'],['?isImageMode=1','awaitWork'],['?isImageMode=0&isImageMode=1','managerUnsupported']]){
  w.history.replaceState(null,'',path)
  assert.equal(run(valid).status,status)
}
w.history.replaceState(null,'',url)
const load=(html,p={})=>run(shell(html.includes('全部评论')?html:base+html),bound,p)
const comments='<div class="comment-thread"><div class="comment-item" data-comment-id="head">'+
 '<span class="nickname" data-user-id="u1">甲</span><div class="comment-content">样例？<img alt="[笑]"><div hidden>秘密</div></div>'+
 '<span class="like-count">8</span><time>今天</time><button>回复</button></div>'+
 '<div class="reply-list"><div class="reply-item" data-comment-id="sub"><span class="user-name">乙</span>'+
 '<span class="author-tag">作者</span><div class="reply-content">示例</div></div>'+
 '<button class="reply-more">展开 1 条回复</button><button>收起回复</button></div></div>'
let c=load('<h3>全部评论（3）</h3>'+comments,{skip:0})
assert.equal(c.rows.length,2)
assert.equal(c.rows[0].body,'样例？[笑]')
assert.equal(c.rows[1].parent,c.rows[0].key)
assert.equal(c.total,3)
assert.equal(c.rows[1].mine,true)
assert.equal(c.attempt,'id:head')
assert.equal(c.invalid,0)
assert.equal(load(comments,{known:['head']}).rows[0].known,true)
const item=(name,text,mine)=>'<div class="'+(mine?'indent':'normal')+'"><img alt="头像"><div><div><span>'+name+'</span>'+(mine?'<span>作者</span>':'')+'<span>2026/07/09 12:30</span></div><div><span>'+text+'</span><button>回复</button><button>删除</button></div></div></div>'
const group=(name,content)=>'<div>'+item(name,content,false)+'<div>'+item('样例作者','一样的回复',true)+'</div></div>'
const pane='<div><button>写评论</button><button>评论权限</button><span>全部评论</span></div>'+group('作者','第一问')+group('乙','第二问')
c=load(pane)
assert.equal(c.rows.length,4)
assert.equal(c.rows[0].mine,false)
assert.equal(c.rows[0].name,'作者')
assert.equal(c.rows[0].body,'第一问')
assert.equal(c.rows[1].mine,true)
assert.equal(c.rows[1].body,'一样的回复')
assert.equal(c.rows[1].parent,c.rows[0].key)
assert.equal(c.rows[3].parent,c.rows[2].key)
assert.notEqual(c.rows[1].key,c.rows[3].key)
assert.equal(c.total,null)
assert.equal(c.invalid,0)
assert.equal(load('<div class="empty">暂无评论</div>').empty,true)
assert.equal(load('<div>全部评论</div><button>写评论</button>').status,'loading')
assert.equal(load('<div>全部评论</div><time>2026/06/22 11:00</time>').status,'loading')
assert.equal(clicks,0)
console.log('Management rows offline fixtures OK')
w.close()

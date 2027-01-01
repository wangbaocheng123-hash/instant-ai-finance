// The management pane may not label its total, author or reply classes.
// Exercise the real scanner with only synthetic markup and no network.
const assert=require('node:assert/strict'),fs=require('node:fs'),{JSDOM}=require('jsdom')
const url='https://channels.weixin.qq.com/platform/interaction/comment?isImageMode=0'
const {window:w}=new JSDOM('<body></body>',{url,runScripts:'outside-only'})
const doc=w.document,proto=w.HTMLElement.prototype
Object.defineProperty(proto,'innerText',{get(){return this.textContent}})
proto.getClientRects=function(){return this.closest('[hidden]')?[]:[this.getBoundingClientRect()]}
proto.getBoundingClientRect=function(){return {left:this.className==='indented'?34:0}}
proto.scrollIntoView=function(){}
let clicks=0
doc.addEventListener('click',()=>clicks++)
const read=w.eval('('+fs.readFileSync(require.resolve('../app/scan.js'),'utf8')+')')
const job={platform:'wxv',creator:true,item:'718',expectedTitle:'纸船试作',expectedPublished:'2026-09-10 09:05'}
const load=html=>{
  doc.body.innerHTML='<section><div><span role="tab" aria-selected="true">视频</span><span>图文</span></div>'+
    '<div><span>全部视频</span>共392个</div><article class="active" data-feed-id="718"><img><p>纸船试作</p>'+
    '<time>2026/09/10 09:05</time><span><i></i>9</span></article><div>共392条评论</div></section>'+
    '<section><header><h3>纸船试作</h3><time>2026年09月10日 09:05</time><div>共78条评论</div></header>'+
    '<div><span>全部评论</span><button>评论权限</button><button>写评论</button></div><div id="pane" style="overflow-y:auto">'+html+'</div></section>'
  return doc.getElementById('pane')
}
const scan=(state={})=>JSON.parse(JSON.stringify(read(job,{skip:-2,...state})))
const entry=(name,body,author=false,raw=false)=>'<div class="row-x"><img class="'+(author?'indented':'base')+'"><div class="content">'+
  '<div>'+(raw?name:'<b>'+name+'</b>')+(author?'<i><em>作者</em></i>':'')+'<span>2026/09/10 11:13</span></div>'+
  '<div><p>'+body+'</p><button>写评论</button><button>删除</button></div></div></div>'
const thread=(name,body,raw=false)=>'<div>'+entry(name,body,false,raw)+entry('样例作者','统一的示例答复',true,raw)+'</div>'
const data=thread('作者','共93条评论')+thread('共27条评论','别的提问',true)+thread('甲','第三楼')
const count='<div class="v-432">共 <span><b>6</b></span> 条评论</div>'
load(count+data)
const c=scan()
assert.equal(c.status,'reading')
assert.equal(c.total,6)
assert.equal(c.rows.length,6)
assert.equal(c.rows[0].name,'作者')
assert.equal(c.rows[2].name,'共27条评论')
assert.equal(c.rows[0].body,'共93条评论')
assert.equal(c.invalid,0)
for(let i=0;i<6;i+=2){
  assert.equal(c.rows[i].parent,'')
  assert.equal(c.rows[i].mine,false)
  assert.equal(c.rows[i+1].mine,true)
  assert.equal(c.rows[i+1].name,'样例作者')
  assert.equal(c.rows[i+1].parent,c.rows[i].key)
}
assert.equal(new Set(c.rows.map(r=>r.key)).size,6)
assert.deepEqual(scan().rows,c.rows)
const reply=entry('样例作者','三号答复',true).replace('<b>样例作者</b><i><em>作者</em></i>','<span><b>样例作者</b><em>作者</em></span>')
load('<div>'+entry('甲','展开3条回复')+'<div>'+reply+'</div></div>')
const nested=scan()
assert.equal(nested.rows[1].mine,true)
assert.equal(nested.rows[1].name,'样例作者')
assert.equal(nested.rows[1].parent,nested.rows[0].key)
assert.deepEqual(nested.groups,[])
load('<div class="comment-group">'+entry('丙','待展开')+'<span>展开3条回复</span></div>')
const folded=scan({skip:0})
assert.deepEqual(folded.groups,[folded.rows[0].key])
assert.equal(folded.attempt,folded.rows[0].key)
const known='<article data-comment-id="abc"><b class="nickname">共98条评论</b><p class="comment-text">共88条评论</p></article>'
for(const header of ['<span>共6条评论</span>','<p><span>共</span> <strong>6</strong> <em>条评论</em></p>','<h3 class="comment-count">6</h3>']){
  load(header+known)
  assert.equal(scan().total,6)
}
load('<h3>7</h3><span>共192个</span><button>共9条评论</button><span hidden>共36条评论</span>'+data+'<p>共44条评论</p>')
assert.equal(scan().total,null)
load(count+'<div>共3条评论</div>'+known)
assert.equal(scan().total,null)
assert.ok(scan().invalid>0)
load(count)
assert.equal(scan().status,'loading')
const pane=load(count+known+'<div class="comment-thread"><article data-comment-id="abc2"><b class="nickname">模拟甲</b>'+
  '<p class="comment-text">问答示例</p><button>展开 4 条回复</button></article></div>')
Object.defineProperties(pane,{scrollHeight:{value:900},clientHeight:{value:200}})
assert.equal(scan({skip:-1}).rows.length,2)
assert.ok(pane.scrollTop>0)
scan({skip:-3})
assert.equal(pane.scrollTop,0)
assert.deepEqual(scan({skip:0,target:'id:abc2'}).groups,['id:abc2'])
assert.equal(scan({skip:0,target:'id:abc2'}).attempt,'id:abc2')
// No object ID on the dashboard or either manager pane. The current
// channel is visible and the two independent work headers still agree.
load(count+data)
doc.querySelector('[data-feed-id]').removeAttribute('data-feed-id')
doc.body.insertAdjacentHTML('afterbegin','<section><span>视频号ID：</span><span>fakeOwner25</span></section>')
const local={...job,item:'',catalogue:{channel:'fakeOwner25',cover:'',others:[]},allowLocal:true}
const verified=read({...local,probe:true},{})
assert.equal(verified.status,'bound')
assert.equal(verified.localMatch,true)
assert.ok(!verified.rows)
assert.equal(verified.diag.accountMatch,1)
const simulated=read({...local,localRead:true},{skip:-2})
assert.equal(simulated.localMatch,true)
assert.equal(simulated.total,6)
assert.equal(simulated.rows.length,6)
assert.equal(simulated.rows.filter(r=>r.mine&&r.parent).length,3)
doc.querySelector('section span:last-child').textContent='fakeOwner26'
assert.equal(read({...local,localRead:true},{skip:-2}).status,'accountChanged')
assert.equal(clicks,0)
w.close()
console.log('Management total, author rows, scrolling and manual replies passed')

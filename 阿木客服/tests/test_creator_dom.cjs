// Local dashboard fixtures only. Execute the standalone function Chrome injects.
const assert=require('node:assert/strict')
const fs=require('node:fs')
const {JSDOM}=require('jsdom')
const source=fs.readFileSync(require.resolve('../app/worker.js'),'utf8')
const a=source.indexOf('function amuNotes('),b=source.indexOf('// END_AMU_NOTES',a)
assert(a>=0&&b>a)
const home='https://creator.xiaohongshu.com/new/note-manager'
const {window:w}=new JSDOM('<body></body>',{url:home,runScripts:'outside-only'})
const d=w.document,proto=w.HTMLElement.prototype
Object.defineProperty(proto,'innerText',{get(){return this.textContent}})
proto.getClientRects=function(){return this.closest('[hidden]')?[]:[{}]}
let target,blocked=false,clicks=[]
proto.scrollIntoView=function(){target=this}
d.elementFromPoint=()=>blocked?d.body:target
d.addEventListener('click',e=>{e.preventDefault();clicks.push(e.target.textContent.trim())})
const read=w.eval('('+source.slice(a,b)+')')
const scan=(state={})=>JSON.parse(JSON.stringify(read(state)))
const id='ABCD1234ABCD1234',url='https://www.xiaohongshu.com/explore/'+id
const tabs='<div class="tab-list"><span class="tab-item">全部笔记</span><span class="tab-item tab-item--active">已发布（3）</span></div>'
const card=(name,when,extra='')=>`<div class="note-item"><div class="title">${name}</div><div class="time">发布于 ${when}</div>${extra}<button>删除</button></div>`
const current=card('刨木','2026年2月3日 9:03:05').replace('class="title"','class="title" role="link"')
const old=card('老笔记','2024-12-10 11:10','<a href="'+url+'?xsec_token=mock&private=omit">作品</a><span class="tag">置顶</span>')
const third=card('锯木','2025/12/10 11:10','<span data-note-id="abcde12345678901">已发布</span>')
const list=old+current+third
const load=(html,where=home)=>{w.history.replaceState(null,'',where);d.body.innerHTML=html}
load(tabs+list+'<section hidden>'+current+'</section>')
const base=scan()
assert.equal(base.status,'catalog')
assert.equal(base.canLatest,true)
assert.equal(base.notes.length,3)
assert.deepEqual(base.notes[0],{item:id.toLowerCase(),url:url.toLowerCase()+'?xsec_token=mock',published:'2024-12-10 11:10',title:'老笔记'})
assert.deepEqual(base.notes[1],{item:'',url:'',published:'2026-02-03 09:03:05',title:'刨木'})
assert.equal(base.notes[2].item,'abcde12345678901')
assert.equal(base.notes[2].url,'')
const open={open:base.notes[1],notes:base.notes}
assert.equal(scan(open).status,'opening')
assert.deepEqual(clicks,['刨木'])
blocked=true
assert.equal(scan(open).status,'noCover')
blocked=false
assert.equal(scan({...open,open:base.notes[0]}).status,'noCover')
assert.equal(scan({...open,open:{...open.open,item:'1234567890123456'}}).status,'changed')
load(tabs+third+current+old)
assert.equal(scan(open).status,'changed')
assert.equal(scan().canLatest,false)
load(tabs+current+current+third)
const dupe=scan()
assert.equal(dupe.canLatest,false)
assert.equal(scan({notes:dupe.notes,open:dupe.notes[0]}).status,'changed')
for(const dangerous of ['<a href="/new/edit">刨木</a>','<button>刨木</button>','<span class="edit" aria-label="编辑">刨木</span>']){
  load(tabs+list.replace('<div class="title" role="link">刨木</div>',dangerous.replace(/^<([a-z]+)/,'<$1 class="title"')))
  assert.equal(scan(open).status,'noCover')
}
for(const extra of ['<div class="pagination"><i class="active">2</i></div>','<input value="锯子">','<div class="sort">按热度</div>','<div class="sort">发布时间升序</div>']){
  load(tabs+list+extra)
  assert.equal(scan().canLatest,false)
}
load(tabs+list,home+'?page=2')
assert.equal(scan().canLatest,false)
load(tabs+list.replace('2024-12-10 11:10','昨天'))
assert.equal(scan().canLatest,false)
assert.equal(scan().notes[0].published,'')
load(tabs+list.replace('2025/12/10','2025/02/30'))
assert.equal(scan().notes[2].published,'')
for(const label of ['草稿','未通过','审核中','仅自己可见','不可见','定时发布']){
  load(tabs+list+card('不要读','2026/12/01 11:12','<span class="status">'+label+'</span>'))
  assert.deepEqual(scan().notes,base.notes)
}
load('<div role="tab">已发布 (0)</div><button>发布</button>')
assert.equal(scan().status,'loading')
assert.deepEqual(clicks,['刨木','已发布 (0)'])
d.querySelector('[role=tab]').setAttribute('aria-selected','true')
assert.equal(scan().status,'empty')
load('<button>发布</button><div role="tab">已发布设置</div>')
assert.equal(scan().status,'loading')
load(tabs+list+'<div class="login-mask">请先登录</div>')
assert.equal(scan(open).status,'login')
load('<div role="dialog">安全验证</div>')
assert.equal(scan().status,'login')
load(tabs+list,'/new/other')
assert.equal(scan().status,'other')
assert.deepEqual(clicks,['刨木','已发布 (0)'])
// Plain text tabs, no anchors, cover on the left and an older pinned card first.
const bare='<section><div><span>全部 300</span><span>已发布</span><span>审核中</span><span>未通过</span><span>定时发布</span></div><input placeholder="搜索已发布的笔记"></section>'
const row=(title,time,pin='')=>'<article><div class="cover-frame"><img><span>'+pin+'</span></div><section><strong>'+title+'</strong><p>'+time+'</p><div>10 1 0 0</div></section><button>编辑</button></article>'
const entries=row('旧物','2024-12-23 19:30','置顶')+row('新的作品','2027-01-01 10:12')+row('先前作品','2026-11-14 11:10')
load(bare+entries)
// The search placeholder also appears under 全部. Explicitly select 已发布.
assert.equal(scan({selectPublished:true}).step,'selectTab')
assert.equal(clicks.at(-1),'已发布')
const found=scan()
assert.equal(found.canLatest,true)
assert.deepEqual(found.notes.map(n=>n.title),['旧物','新的作品','先前作品'])
assert.equal(scan({open:found.notes[1],notes:found.notes}).status,'opening')
assert.ok(target.closest('.cover-frame'))
assert.equal(target.closest('article').querySelector('strong').textContent,'新的作品')
load(bare+entries.replace('新的作品','不同笔记'))
assert.equal(scan({open:found.notes[1],notes:found.notes}).status,'changed')
load(tabs+list.replace(' role="link"',''))
assert.equal(scan(open).status,'noCover')
// Narrow metadata column inside a wider card. Cover/pin are its sibling.
const column=(title,when,pin='')=>'<article><div class="thumb"><img><span>'+pin+'</span></div><div class="note-item"><div class="title">'+title+'</div><div class="time">'+when+'</div></div></article>'
load(bare+column('旧作品','2023-01-02 15:00','置顶')+column('最新作品','2026-12-21 09:00')+column('同一批','2026-11-12 15:00'))
const rect=(left,top,width,height)=>({left,top,width,height,right:left+width,bottom:top+height})
proto.getBoundingClientRect=function(){
  if(this.matches('.title'))return rect(125,12,230,20)
  if(this.matches('.thumb,img'))return rect(8,8,100,130)
  if(this.matches('article'))return rect(0,0,850,150)
  return rect(125,12,680,110)
}
d.elementFromPoint=()=>target.querySelector('.thumb img')
const actual=scan()
assert.equal(actual.canLatest,true)
assert.equal(actual.notes[1].cover,true)
const opts={open:actual.notes[1],notes:actual.notes}
assert.equal(scan(opts).status,'opening')
assert.equal(target.querySelector('.title').textContent,'最新作品')
const totalClicks=clicks.length
assert.equal(scan({...opts,hint:true}).status,'hint')
assert.match(d.querySelector('[role=status]').textContent,/最新作品/)
assert.equal(scan({dismiss:true}).status,'dismissed')
assert.equal(clicks.length,totalClicks)
w.close()
console.log('Creator dashboard: published cards, ordering, filtering, login and safe opening passed')

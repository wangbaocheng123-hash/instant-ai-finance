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
const current=card('刨木','2026年2月3日 9:03:05')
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
assert.equal(scan(open).status,'uncertain')
blocked=false
assert.equal(scan({...open,open:base.notes[0]}).status,'uncertain')
assert.equal(scan({...open,open:{...open.open,item:'1234567890123456'}}).status,'uncertain')
load(tabs+third+current+old)
assert.equal(scan(open).status,'uncertain')
assert.equal(scan().canLatest,false)
load(tabs+current+current+third)
const dupe=scan()
assert.equal(dupe.canLatest,false)
assert.equal(scan({notes:dupe.notes,open:dupe.notes[0]}).status,'uncertain')
for(const dangerous of ['<a href="/new/edit">刨木</a>','<button>刨木</button>','<span class="edit" aria-label="编辑">刨木</span>']){
  load(tabs+list.replace('<div class="title">刨木</div>',dangerous.replace(/^<([a-z]+)/,'<$1 class="title"')))
  assert.equal(scan(open).status,'uncertain')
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
w.close()
console.log('Creator dashboard: published cards, ordering, filtering, login and safe opening passed')

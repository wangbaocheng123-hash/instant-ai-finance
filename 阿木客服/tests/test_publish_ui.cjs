// Offline publishing surface. The fixture never starts a browser or contacts a platform.
const assert=require('node:assert/strict')
const fs=require('node:fs'),path=require('node:path')
const {JSDOM}=require('jsdom')
const page=new JSDOM(`<main>
 <header id="publishHead">
  <button class="pnav" data-pub="nav" data-key="edit"></button>
  <button id="pJobTab" class="pnav" data-pub="nav" data-key="jobs"></button>
 </header>
 <div id="publishPane"></div><div id="dc"></div>
</main>`,{runScripts:'outside-only'})
const w=page.window,doc=w.document,release=w.close.bind(w)
const q=sel=>doc.querySelector(sel),qa=sel=>[...doc.querySelectorAll(sel)]
const key=(action,id)=>'[data-pub="'+action+'"]'+(id?'[data-key="'+id+'"]':'')
const next=()=>new Promise(resolve=>setImmediate(resolve))
async function click(sel){
 const el=q(sel)
 assert(el,sel)
 assert(!el.disabled,sel)
 el.click()
 await next()
}
function type(sel,value,kind='input'){
 q(sel).value=value
 q(sel).dispatchEvent(new w.Event(kind,{bubbles:true}))
}
const labels={
 dy:'抖音',xhs:'小红书',wxv:'视频号',bili:'哔哩哔哩',weibo:'微博',baijia:'百家号',penguin:'企鹅号',
 wechat:'微信公众号',sohu:'搜狐视频',toutiao:'今日头条',tiktok:'TikTok',youtube:'YouTube',facebook:'Facebook',instagram:'Instagram'
}
const table=Object.entries(labels).map(([id,label],i)=>({id,label,region:i<10?'cn':'global',browser:i<4}))
const work={
 id:'w',rev:1,path:'sample',name:'test',
 files:[{name:'成片.mp4',size:12},{name:'封面.jpg',size:6},{name:'youtube_成片.mp4',size:10}],
 draft:{
  common:{title:'测试标题',body:'示例正文',tags:['tag']},keywords:[],selected:['dy'],
  platforms:Object.fromEntries(table.map(s=>[s.id,{account:'测试'+s.id,video:'',cover:'',mount:''}]))
 }
}
const data={works:[work],jobs:[],defaults:{},portals:['dy','xhs','wxv','bili']}
const requests=[],events=[],unknown=[]
const reply=value=>JSON.parse(JSON.stringify(value))
async function call(op,p){
 requests.push([op,p])
 if(op==='publish.load')return reply(data)
 if(op==='publish.save'){
  work.rev+=1
  work.draft=reply(p.draft)
  return {rev:work.rev}
 }
 if(op==='publish.video'||op==='publish.thumbnail')return ''
 if(op==='publish.create'){
  data.jobs=p.targets.map(t=>({...work.draft.common,...t,id:t.platform,workId:work.id,
   account:work.draft.platforms[t.platform].account,name:'示例',state:'ready',url:'',vid:'',note:''}))
  return reply(data)
 }
 if(op==='publish.portal')return // Mock request only, no navigation or external action.
 if(op==='publish.state'){
  const j=data.jobs.find(j=>j.id===p.id)
  j.state=p.state
  j.vid=j.platform+':'+p.vid
  return reply(data)
 }
 if(op==='list')return {options:[
  {platform:'youtube',vid:'youtube:bbb',account:'测试账号',url:'',key:'wrong-video'},
  {platform:'youtube',vid:'youtube:abc',account:'测试其他账号',url:'',key:'wrong-account'},
  {platform:'youtube',vid:'youtube:abc',account:'测试账号',url:'',key:'good'}
 ]}
 unknown.push(op)
 throw Error(op)
}
Object.assign(w,{
 $:id=>doc.getElementById(id),platform:'dy',section:'publish',regionLabels:{cn:'国内',global:'国外'},
 regionMembers:k=>table.filter(t=>t.region===k),regionOf:id=>table.find(s=>s.id===id)?.region,
 list:{platforms:table,demo:false},
 esc:s=>String(s).replaceAll('<','&lt;').replaceAll('"','&quot;'),btn:()=>'',icon:()=>'',
 modal:(title,body)=>q('#dc').innerHTML=body,close:()=>q('#dc').innerHTML='',toast:s=>events.push(s),
 changeScope:(...args)=>events.push(args),call
})
const source=fs.readFileSync(path.resolve(__dirname,'../publish/publish.js'),'utf8')
w.eval(source+'\nwindow.pub=publisher')
const portals=()=>requests.filter(([op])=>op==='publish.portal').map(([,p])=>p.id)
const visible=()=>qa('[data-platform]').map(el=>el.dataset.platform)
async function run(){
 await w.pub.enter()
 assert.deepEqual(visible(),Object.keys(labels).slice(0,10))
 await click(key('region','global'))
 assert.deepEqual(visible(),Object.keys(labels).slice(10))
 await click(key('all'))
 assert.equal(q('#pSelected').textContent,'已选 5 / 14')
 await click(key('region','cn'))
 await click(key('all'))
 assert.equal(q('#pSelected').textContent,'已选 14 / 14')
 await click(key('all'))
 assert.equal(q('#pSelected').textContent,'已选 4 / 14')
 assert.equal(w.platform,'dy')

 // The current preview/editor may be outside the visible group.
 await click(key('tab','youtube'))
 type('#pTitle','独立标题')
 type('#pAccount','测试账号')
 await click(key('region','all'))
 assert.deepEqual(visible(),Object.keys(labels))
 assert(q('#pLabel-youtube').textContent.includes('测试账号'))
 assert.equal(q('#pTitle').value,'独立标题')
 await click(key('review'))
 assert.equal(work.draft.common.title,'测试标题')
 assert.equal(work.draft.platforms.youtube.title,'独立标题')
 assert(!q('#pLaunch'))
 assert(!q(key('createOpen')))
 assert(q(key('create')))
 assert(q('#dc').textContent.includes('youtube_成片.mp4'))
 w.close()

 // Mixed batch does not pass manual-only targets to the portal API.
 await click('[data-platform="dy"]')
 await click(key('review'))
 assert(q('#pLaunch'))
 assert(q(key('createOpen')).textContent.includes('打开 1 个后台'))
 assert.deepEqual(portals(),[])
 await click(key('createOpen'))
 assert.deepEqual(portals(),['dy'])
 assert.equal(data.jobs.length,5)
 await click(key('handle','youtube'))
 assert(!q(key('portal')))
 type('#pResult','done','change')
 assert(q('#pVid'))
 assert(!q('#pUrl'))
 type('#pVid','abc')
 await click(key('state','youtube'))
 assert.equal(requests.at(-1)[1].vid,'abc')
 assert(!Object.hasOwn(requests.at(-1)[1],'url'))
 await click(key('comments','youtube'))
 assert.deepEqual(events.at(-1),['youtube','good',0,false])
 await click(key('handle','dy'))
 assert(q(key('portal')))
 assert(q('#pUrl'))
 assert(!q('#pVid'))
 w.close()

 await click(key('nav','edit'))
 w.platform='instagram'
 w.pub.syncRegion()
 assert.equal(visible().length,4)
 assert.equal(q('#pSelected').textContent,'已选 5 / 14')
 await click(key('region','all'))
 await click(key('all'))
 assert.equal(q('#pSelected').textContent,'已选 14 / 14')
 await click(key('all'))
 assert.equal(q('#pSelected').textContent,'已选 0 / 14')
 await w.pub.flush()
 assert.deepEqual(portals(),['dy'])
 assert.deepEqual(unknown,[])
 console.log('Offline publishing UI passed: 14 platforms, cross-group drafts, mixed batches, manual ID and scope')
}
run().catch(err=>{console.error(events,err);process.exitCode=1}).finally(release)

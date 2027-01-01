// The actual extension worker with an in-memory tab, creator catalogue and desk bridge.
const assert=require('node:assert/strict')
const fs=require('node:fs'),vm=require('node:vm')
const {JSDOM}=require('jsdom')
const source=f=>fs.readFileSync(require.resolve('../app/'+f),'utf8')
const address='http://127.0.0.1:1234/amu-v1/'+'a'.repeat(48)
const sites={xhs:'www.xiaohongshu.com',creator:'creator.xiaohongshu.com'}
const manager='https://creator.xiaohongshu.com/new/note-manager'
const access='chrome-extension://'+'b'.repeat(32)+'/access.html'
const spec={creator:true,platform:'xhs',item:'creator',canonical:'',url:manager}
const note={title:'木工笔记',published:'2026-12-12 10:12',item:'abcdef1234567890abcdef01'}
const next={published:'2026-12-11 08:00',item:'abcdef1234567890abcdef02',title:'另一篇笔记'}
const link=n=>'https://www.xiaohongshu.com/explore/'+n.item
const withParam=n=>link(n)+'?xsec_token=temporary-'+n.item+'&xsec_source=pc'
const catalog=notes=>({status:'catalog',canLatest:true,notes:notes.map(n=>({...n,url:withParam(n)}))})

async function run(mode){
  let current=address,granted=!['approve','deny'].includes(mode),round=0
  const moves=[],posts=[],calls=[],clicks=[]
  const cover=['waitClick','cancelClick','cover','child','noopener','badtitle','ambiguous','dupetitle','titlelogin'].includes(mode)
  const stub={...note,item:'',url:''}
  const children=[{id:2,openerTabId:1,url:link(next)}] // Already open before the cover is clicked.
  function inject(func,args,url,html){
    const {window:w}=new JSDOM(html,{url,runScripts:'outside-only'})
    const proto=w.HTMLElement.prototype
    Object.defineProperty(proto,'innerText',{get(){return this.textContent}})
    proto.getClientRects=function(){return this.closest('[hidden]')?[]:[{}]}
    let center
    proto.scrollIntoView=function(){center=this}
    w.document.elementFromPoint=()=>center
    const clicks=[]
    w.document.addEventListener('click',e=>clicks.push(e.target.className))
    try{
      const result=w.eval('('+func.toString()+')')(...args)
      return {result,clicks}
    }finally{w.close()}
  }
  const chrome={
    runtime:{getURL:()=>access,getManifest:()=>({optional_host_permissions:['https://'+sites.creator+'/*']}),onMessage:{addListener(){}}},
    permissions:{contains:async({origins})=>granted&&origins.every(x=>x==='https://'+sites.creator+'/*')},
    tabs:{
      get:async id=>({url:id===1?current:children.find(t=>t.id===id).url,status:'complete',windowId:1,index:3}),
      query:async()=>children.slice(),
      update:async(id,{url})=>{moves.push(url);current=url}
    },
    windows:{get:async()=>({state:'normal'})},
    scripting:{executeScript:async({target,func,args})=>{
      const tab=await chrome.tabs.get(target.tabId)
      calls.push({name:func.name,url:tab.url,tab:target.tabId,args:JSON.parse(JSON.stringify(args||[])),granted})
      if(func.name==='amuNotes'){
        if(mode==='login')return [{result:{status:'login'}}]
        if(cover){
          const html='<span role="tab" aria-selected="true">已发布 (1)</span><div class="note-item">'+
            '<button class="note-title">'+stub.title+'</button><span class="time">'+stub.published+'</span>'+
            '<div class="note-cover"></div><button class="delete">删除</button></div>'
          const page=inject(func,args,tab.url,html)
          clicks.push(...page.clicks)
          if(page.result.status!=='opening')return [{result:page.result}]
          if(['waitClick','cancelClick'].includes(mode))return [{result:{status:'opening'}}]
          if(!['child','noopener','ambiguous'].includes(mode))current=withParam(note)
          else{
            children.push({id:3,active:true,index:4,openerTabId:mode==="noopener"?undefined:1,url:withParam(note)})
            if(mode==='ambiguous')children.push({id:4,openerTabId:1,url:link(next)})
          }
          return [{result:{status:'opening'}}]
        }
        return [{result:catalog(mode==='unstable'&&round?[next,note]:[note,next])}]
      }
      if(func.name==='amuNoteTitle'){
        const html='<div id="detail-title">'+(mode==='badtitle'?next.title:note.title)+'</div>'+
          (mode==='dupetitle'?'<span class="note-title">同名位置</span>':'')+
          (mode==='titlelogin'?'<div class="login-mask">请登录</div>':'')
        return [{result:inject(func,args,tab.url,html).result}]
      }
      if(func.name==='amuScan')return [{result:{status:'reading',rows:[],total:0,groups:[],invalid:0,empty:true,ended:true}}]
      throw Error('unexpected injection')
    }}
  }
  const ctx=vm.createContext({chrome,URL,TextEncoder,crypto:require('node:crypto').webcrypto,amuPair:'offline-test',
    setTimeout:fn=>fn(),importScripts:()=>vm.runInContext(source('scan.js'),ctx),
    fetch:async(url,opts)=>{
      assert.equal(url,address)
      const msg=JSON.parse(opts.body)
      const ack=reply=>({ok:true,json:()=>reply})
      if(msg.nonce){
        assert.equal(msg.creator,2)
        const info=JSON.stringify({spec,sites,known:[],session:'mock'})
        return ack({info,proof:await ctx.sign(msg.nonce+':'+info)})
      }
      assert.equal(opts.headers['X-Amu'],'mock')
      assert.ok(posts.length<9,'worker did not stop')
      posts.push(msg)
      if(msg.status==='access'){
        granted=mode==='approve'
        return ack({done:!granted})
      }
      if(msg.status==='catalog'){
        round++
        if(mode==='unstable')return ack({noteIndex:round===2?0:-1})
        if(mode==='mismatch'&&round===2)return ack({noteIndex:0,note:next})
        if(round===2&&mode==='leave')current=link(next)
        return ack({noteIndex:round===1?-1:mode==='manual'?1:0})
      }
      if(msg.status==='awaitNote')return ack({done:false})
      if(msg.status==='waitCover'){
        if(mode==='waitClick')current=withParam(note)
        return ack({done:mode==='cancelClick'})
      }
      if(msg.status==='bound')return ack({known:['cid'],skip:-1,done:mode==='stop'})
      if(msg.status==='reading'&&mode==='switch'&&current===withParam(note)){
        current=link(next)
        return ack({known:['cid'],skip:-2})
      }
      return ack({done:true})
    }})
  vm.runInContext(source('worker.js'),ctx)
  await ctx.collect(address,1)
  assert.doesNotMatch(JSON.stringify(posts),/xsec_token|temporary-|https?:\/\//)
  assert.ok(calls.every(c=>c.granted&&c.tab===(['child','noopener'].includes(mode)&&c.name!=='amuNotes'?3:1)),
    'only the permitted task tab or its uniquely identified new child')
  return {moves,posts,calls,clicks,status:posts.map(x=>x.status)}
}

async function test(){
  for(const mode of ['approved','approve']){
    const {moves,posts,calls,status}=await run(mode)
    const extra=mode==='approve'
    assert.deepEqual(status,extra?['access','catalog','catalog','bound','reading']:['catalog','catalog','bound','reading'])
    assert.deepEqual(moves,extra?[access+'?sites=creator',manager,withParam(note)]:[manager,withParam(note)])
    assert.deepEqual(calls.map(c=>c.name),['amuNotes','amuNotes','amuScan'])
    assert.deepEqual(calls.map(c=>c.url),[manager,manager,withParam(note)])
    for(const p of posts.filter(x=>x.status==='catalog')){
      assert.deepEqual(p.notes,[note,next])
      assert.equal(p.canLatest,true)
    }
    for(const p of posts.slice(-2))assert.equal(p.item,note.item)
    const [job,state]=calls.at(-1).args
    assert.equal(job.platform,'xhs')
    assert.equal(job.item,note.item)
    assert.deepEqual(state.known,['cid'])
    assert.equal(state.skip,-1)
  }
  const manual=await run('manual')
  assert.deepEqual(manual.moves,[manager,withParam(next)])
  assert.equal(manual.calls.at(-1).args[0].item,next.item)
  assert.equal(manual.posts.at(-1).item,next.item)
  for(const mode of ['cover','child','noopener','badtitle','ambiguous','dupetitle','titlelogin']){
    const {calls,status,clicks}=await run(mode)
    assert.deepEqual(clicks,['note-cover'])
    assert.deepEqual(calls[2].args[0].open,{...note,item:'',url:'',cover:true})
    if(mode==='ambiguous'){
      assert.equal(status.at(-1),'changed')
      assert.equal(calls.length,3)
      continue
    }
    assert.equal(calls[3].name,'amuNoteTitle')
    assert.equal(calls[3].args[0],note.title)
    if(['badtitle','titlelogin'].includes(mode)){
      assert.equal(status.at(-1),mode==='titlelogin'?'login':'mismatch')
      assert.equal(calls.length,4)
    }else{
      assert.deepEqual(status.slice(-2),['bound','reading'])
      assert.equal(calls[4].name,'amuScan')
      assert.equal(calls[4].url,withParam(note))
    }
  }
  const resumed=await run('waitClick')
  assert.deepEqual(resumed.clicks,['note-cover'])
  assert.deepEqual(resumed.status.slice(-3),['waitCover','bound','reading'])
  const cancelled=await run('cancelClick')
  assert.deepEqual(cancelled.clicks,['note-cover'])
  assert.equal(cancelled.status.at(-1),'waitCover')
  assert.ok(!cancelled.calls.some(c=>c.name==='amuScan'))
  const denied=await run('deny')
  assert.deepEqual(denied.status,['access'])
  assert.deepEqual(denied.moves,[access+'?sites=creator'])
  assert.deepEqual(denied.calls,[])
  for(const mode of ['login','unstable','mismatch','leave','stop']){
    const {calls,moves,status}=await run(mode)
    assert.ok(!calls.some(c=>c.name==='amuScan'))
    if(mode!=='stop')assert.deepEqual(moves,[manager])
    if(mode==='login')assert.deepEqual(status,['login'])
    if(mode==='unstable'||mode==='mismatch')assert.deepEqual(status,['catalog','catalog','changed'])
    if(mode==='leave')assert.equal(status.at(-1),'other')
    if(mode==='stop')assert.equal(status.at(-1),'bound')
  }
  const changed=await run('switch')
  assert.deepEqual(changed.status.slice(-2),['reading','other'])
  assert.equal(changed.calls.filter(c=>c.name==='amuScan').length,1)
  console.log('Creator worker: optional access, stable catalogue, note binding, privacy and interruption verified')
}
test().catch(e=>{console.error(e);process.exitCode=1})

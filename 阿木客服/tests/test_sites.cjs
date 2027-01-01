// Synthetic Chrome APIs, task bridge and page content. No network or user files.
const assert=require('node:assert/strict')
const fs=require('node:fs'),vm=require('node:vm')
const {JSDOM}=require('jsdom')
const source=f=>fs.readFileSync(require.resolve('../app/'+f),'utf8')
const hosts={dy:'www.douyin.com',xhs:'www.xiaohongshu.com',wxv:'channels.weixin.qq.com',bili:'www.bilibili.com'}
const origin=k=>'https://'+hosts[k], pattern=k=>origin(k)+'/*'
const key={dy:'1234567',xhs:'abcdef1234567890abcdef01',wxv:'12345678912345678',bili:'BV1xx411c7mD'}
const links={dy:origin('dy')+'/video/'+key.dy,xhs:origin('xhs')+'/explore/'+key.xhs,
  wxv:origin('wxv')+'/web/pages/feed?objectId='+key.wxv,bili:origin('bili')+'/video/'+key.bili}
const fixtures={
  xhs:'<div class="comments-container"><div class="total">共 1 条评论</div><div class="comment-item" data-comment-id="seen1"><a class="name">甲</a><div class="content">模拟</div></div></div>',
  wxv:'<div class="comment-list"><div class="comment-title">共 1 条评论</div><div class="comment-item"><span class="nickname">甲</span><div class="comment-content">模拟</div></div></div>',
  bili:'<div id="comment"><div class="total-reply">1</div><div class="reply-list"><div class="reply-item"><div class="root-reply-container"><a class="user-name">甲</a><span class="reply-content">模拟</span></div></div></div></div>'
}
const address='http://127.0.0.1:1234/amu-v1/'+'a'.repeat(48)
const access='chrome-extension://'+'b'.repeat(32)+'/access.html'
const otherNote=links.xhs.slice(0,-1)+'2'
const tabs=[
  links.dy+'?tracking=private', otherNote+'?xsec_token=wrong-note',
  origin('xhs')+'/user/profile/author/'+key.xhs.toUpperCase()+'/?xsec_token=matching-note&xsec_source=pc&tracking=private',
  links.bili+'/?p=2&tracking=private',links.wxv+'&key=private',
  origin('wxv')+'/web/pages/feed?feedId=17&tracking=private',links.wxv+'&feedId=20',links.wxv+'&objectId=9',
  origin('xhs')+'/explore',links.xhs+'/extra',origin('bili')+'/video/invalid'
]

async function run(platform,options={}){
  const selected=options.sites||[platform],sites=Object.fromEntries(selected.map(k=>[k,hosts[k]]))
  const spec=platform==='tabs'?{platform,selected}:{platform,item:key[platform],canonical:links[platform],url:options.url||links[platform]}
  const posts=[],queries=[],moves=[],requests=[],grants=new Set(options.granted||[])
  let current=options.before||address,closed=false,injected=0
  const chrome={
    runtime:{getURL:()=>access,getManifest:()=>({optional_host_permissions:['wxv','bili'].map(pattern)}),onMessage:{addListener(){}}},
    permissions:{
      contains:async({origins})=>origins.every(p=>grants.has(p)),
      request:async({origins})=>{
        requests.push(...origins)
        if(options.deny)return false
        origins.forEach(p=>grants.add(p));return true
      }
    },
    tabs:{
      get:async()=>{if(closed)throw Error('closed');return {url:current,status:'complete',windowId:1}},
      update:async(id,{url})=>{moves.push(url);current=url},
      query:async({url})=>{
        queries.push([...url])
        if(options.duringQuery)current=options.duringQuery
        // Deliberately include unrelated platforms to check the worker's own filter.
        return (options.tabs||tabs).map(url=>({url,title:'模拟作品'}))
      },
      remove:async()=>{closed=true}
    },
    windows:{get:async()=>({state:'normal'})},
    scripting:{executeScript:async({func,args})=>{
      injected++
      const {window:w}=new JSDOM(fixtures[platform],{url:current,runScripts:'outside-only'})
      const p=w.HTMLElement.prototype
      Object.defineProperty(p,'innerText',{get(){return this.textContent}})
      p.getClientRects=()=>[{}];p.scrollIntoView=()=>{}
      try{return [{result:w.eval('('+func.toString()+')')(...args)}]}finally{w.close()}
    }}
  }
  async function allow(){
    const buttons=['wxv','bili'].map(k=>`<button hidden id="${k}" data-host="${hosts[k]}"></button>`).join('')
    const {window:w}=new JSDOM(buttons+'<p id="status"></p>',{url:current,runScripts:'outside-only'})
    w.chrome=chrome
    w.eval(source('launch.js'))
    for(const button of w.document.querySelectorAll('button')){
      assert.equal(!button.hidden,selected.includes(button.id)&&!grants.has(pattern(button.id)))
      if(!button.hidden)await button.onclick()
    }
    w.close()
  }
  const ctx=vm.createContext({chrome,URL,TextEncoder,crypto:require('node:crypto').webcrypto,amuPair:'synthetic',
    setTimeout:fn=>fn(),importScripts:()=>vm.runInContext(source('scan.js'),ctx),
    fetch:async(url,opts)=>{
      assert.equal(url,address)
      const msg=JSON.parse(opts.body)
      if(msg.nonce){
        assert.equal(msg.sites,1)
        const info=JSON.stringify({spec,sites,known:options.known||[],session:'mock'})
        const proof=await ctx.sign(msg.nonce+':'+info)
        return {ok:true,json:()=>({info,proof})}
      }
      assert.equal(opts.headers['X-Amu'],'mock')
      assert.ok(posts.length<5,'worker did not stop')
      posts.push(msg)
      if(msg.status==='access'){
        if(options.close || (options.deny&&requests.length))closed=true
        else if(options.leave)current=options.leave
        else if(!options.stop)await allow()
      }
      if(options.switchTo&&posts.length===1)current=options.switchTo
      const done=msg.status==='access'?!!options.stop:!(options.switchTo&&posts.length===1)
      return {ok:true,json:()=>({done,skip:-2})}
    }})
  vm.runInContext(source('worker.js'),ctx)
  await ctx.collect(address,1)
  return {posts,queries,moves,requests,injected,closed,last:posts.at(-1),states:posts.map(p=>p.status)}
}

async function test(){
  const pick=await run('tabs',{sites:['xhs']})
  assert.deepEqual(pick.queries,[[pattern('xhs')]])
  assert.deepEqual(pick.last.works.map(t=>t.url),[otherNote,links.xhs])
  assert.ok(pick.closed)
  const all=await run('tabs',{sites:Object.keys(hosts)})
  assert.deepEqual(all.requests,[pattern('wxv'),pattern('bili')])
  assert.deepEqual(all.last.works.map(t=>t.url),[links.dy,otherNote,links.xhs,links.bili,links.wxv,origin('wxv')+'/web/pages/feed?feedId=17'])
  for(const k of ['xhs','wxv','bili']){
    const r=await run(k)
    assert.deepEqual(r.requests,k==='xhs'?[]:[pattern(k)])
    assert.equal(r.last.status,'reading')
    assert.equal(r.last.rows[0].body,'模拟')
    assert.equal(r.last.total,1)
    assert.equal(r.injected,1)
    assert.doesNotMatch(JSON.stringify(r.posts),/matching-note|wrong-note|private|xsec_token/)
    if(k==='xhs')assert.equal(r.moves.at(-1),links.xhs+'?xsec_token=matching-note&xsec_source=pc')
  }
  const repeat=await run('xhs',{known:['seen1']})
  assert.equal(repeat.last.rows[0].known,true)
  assert.ok(!('body' in repeat.last.rows[0]))
  const unrelated=await run('xhs',{tabs:[otherNote+'?xsec_token=wrong-note']})
  assert.deepEqual(unrelated.moves,[links.xhs])
  const original=links.xhs+'?xsec_token=chosen'
  assert.deepEqual((await run('xhs',{url:original})).moves,[original])
  for(const opts of [{deny:true},{close:true},{leave:links.xhs},{stop:true}]){
    const blocked=await run('bili',opts)
    assert.equal(blocked.last.status,opts.stop?'access':opts.leave?'other':'closed')
    assert.equal(blocked.injected,0)
    assert.deepEqual(blocked.queries,[])
    assert.deepEqual(blocked.moves,[access+'?sites=bili'])
  }
  const denied=await run('tabs',{sites:['wxv'],deny:true})
  assert.deepEqual(denied.queries,[])
  const switched=await run('xhs',{switchTo:otherNote})
  assert.deepEqual(switched.states,['reading','other'])
  assert.equal(switched.last.rows,undefined)
  for(const opts of [{before:links.bili},{duringQuery:links.bili}]){
    const gone=await run('tabs',{sites:['xhs'],...opts})
    assert.deepEqual(gone.states,['other'])
    assert.equal(gone.closed,false)
    if(opts.before)assert.deepEqual(gone.queries,[])
  }
  const granted=await run('wxv',{granted:[pattern('wxv')]})
  assert.deepEqual(granted.moves,[links.wxv])
  assert.deepEqual(granted.requests,[])
  const gone=await run('xhs',{before:links.bili})
  assert.deepEqual(gone.moves,[])
  assert.equal(gone.injected,0)
  console.log('Offline platform tabs, optional permissions, work isolation and reading verified')
}
test().catch(e=>{console.error(e);process.exitCode=1})

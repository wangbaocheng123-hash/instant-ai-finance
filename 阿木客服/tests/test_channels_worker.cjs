// Run the actual worker and injected readers in synthetic pages only.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict')
const {JSDOM}=require('jsdom')
const source=n=>fs.readFileSync(require.resolve('../app/'+n),'utf8')
const host='channels.weixin.qq.com',site='https://'+host,home=site+'/platform',list=home+'/post/list'
const address='http://127.0.0.1:1234/amu-v1/'+'a'.repeat(48)
const access='chrome-extension://'+'b'.repeat(32)+'/access.html'
const id='18000000000000000001'
const target=site+'/web/pages/feed?feedId='+id
const spec={creator:true,platform:'wxv',item:'creator',canonical:'',url:home}
const comments='<section class="comment-list"><p class="comment-title">共 2 条评论</p>'+
 '<article class="comment-item" data-comment-id="k1"><span class="nickname">甲</span><p class="comment-content">样例？</p>'+
 '<div class="reply-list"><article class="reply-item" data-comment-id="k2"><span class="nickname">乙</span>'+
 '<p class="reply-content">样例回复</p></article></div></article><div class="no-more">已到底</div></section>'
const panel=n=>'<div class="comment-drawer" data-object-id="'+n+'"><h2 class="feed-title">新作品</h2>'+comments+'</div>'
const card=(n,title,time,ops)=>'<article class="feed-item" '+(n?'data-feed-id="'+n+'"':'')+'><div class="feed-title">'+title+
  '</div><time>'+time+'</time>'+ops+'<button>回复</button><button>发布</button><button>删除</button></article>'
const listing=(mode,changed=false)=>'<span role="tab" aria-selected="true">已发表</span>'+
  card('135','旧作品','2025-11-13 14:36','<b class="tag">置顶</b>')+
  card(mode==='noId'?'':id,changed?'已变化':'新作品','2026-12-20 15:21',mode==='direct'?'<a href="'+target+'&private=ignore">打开</a>':
    mode==='field'?'':'<button type="button">查看评论</button>')+
  card('123','第三条','2026-12-15 16:40','')
async function run(mode){
  let location=address,html='',child=null,granted=!['allow','deny'].includes(mode),round=0
  const actions=[],moves=[],posted=[]
  const chrome={
    runtime:{getURL:()=>access,getManifest:()=>({optional_host_permissions:[site+'/*']}),onMessage:{addListener(){}}},
    permissions:{contains:async({origins})=>{assert.deepEqual([...origins],[site+'/*']);return granted}},
    tabs:{
      get:async n=>({id:n,url:n===2?child:location,windowId:1,status:'complete'}),
      query:async()=>[{id:9,url:target,openerTabId:1},...(child?[{id:2,openerTabId:1,url:child}]:[])],
      update:async(n,{url})=>{
        assert.equal(n,1)
        location=url;moves.push(url)
        if(url===home)html=mode==='login'?'<div class="login-mask">请登录</div>':mode==='blocked'?'<div role="alert">访问受限</div>':
          '<a href="/platform/post/list">作品管理</a>'
        else if(url===target)html=comments
        else assert.equal(url,access+'?sites=wxv')
      }
    },
    windows:{get:async()=>({state:'normal'})},
    scripting:{executeScript:async({target:where,func,args})=>{
      assert.ok(granted)
      const {window:w}=new JSDOM(where.tabId===2?comments:html,{url:where.tabId===2?child:location,runScripts:'outside-only'})
      const proto=w.HTMLElement.prototype
      Object.defineProperty(proto,'innerText',{get(){return this.textContent}})
      proto.getClientRects=()=>[{}]
      let center
      proto.scrollIntoView=function(){center=this}
      w.document.elementFromPoint=()=>center
      w.document.addEventListener('click',ev=>{
        ev.preventDefault()
        const label=ev.target.textContent
        actions.push(label)
        if(label==='作品管理'){location=list;html=listing(mode)}
        if(label==='查看评论'){
          if(mode==='child'){child=target;return}
          html+=mode==='mixed'?comments:panel(mode==='wrong'?'123':id)
        }
      })
      try{return [{result:w.eval('('+func.toString()+')')(...args)}]}finally{w.close()}
    }}
  }
  const ctx=vm.createContext({chrome,URL,TextEncoder,crypto:require('node:crypto').webcrypto,amuPair:'testing',
    setTimeout:fn=>fn(),importScripts:()=>vm.runInContext(source('scan.js'),ctx),
    fetch:async(url,options)=>{
      assert.equal(url,address)
      const p=JSON.parse(options.body)
      const ack=v=>({ok:true,json:()=>v})
      if(p.nonce){
        assert.equal(p.wxvCreator,1)
        const info=JSON.stringify({spec,sites:{wxv:host},known:[],session:'testing'})
        return ack({info,proof:await ctx.sign(p.nonce+':'+info)})
      }
      assert.equal(options.headers['X-Amu'],'testing')
      assert.ok(posted.length<12,'bounded task')
      posted.push(p)
      if(p.status==='access'){granted=mode==='allow';return ack({done:!granted})}
      if(p.status==='loading')return ack({done:false})
      if(p.status==='catalog'){
        assert.equal(p.canLatest,true)
        assert.deepEqual(p.notes.map(n=>n.title),['旧作品','新作品','第三条'])
        if(++round===1)return ack({noteIndex:-1})
        if(mode==='stale')html=listing(mode,true)
        return ack({noteIndex:1,note:p.notes[1]})
      }
      if(p.status==='bound'){
        assert.equal(p.item,id)
        if(mode==='switch')html=panel('555')
        return ack({known:['k1'],skip:-2})
      }
      return ack({done:true})
    }})
  vm.runInContext(source('worker.js'),ctx)
  await ctx.collect(address,1)
  assert.doesNotMatch(JSON.stringify(posted),/private=|\/platform\/post|\/platform\?/)
  assert.ok(actions.every(x=>x==='作品管理'||x==='查看评论'))
  return {actions,posted,moves,last:posted.at(-1)}
}
async function main(){
  for(const mode of ['allow','direct','field','drawer','child','noId']){
    const {moves,last,actions}=await run(mode)
    assert.equal(last.status,'reading',mode)
    assert.equal(last.item,id)
    assert.equal(last.total,2)
    assert.equal(last.rows[0].known,true)
    assert.equal(last.rows[1].parent,'id:k1')
    if(mode==='direct'||mode==='field'){
      assert.deepEqual(actions,['作品管理'])
      assert.deepEqual(moves,[home,target])
    }else assert.deepEqual(actions,['作品管理','查看评论'])
  }
  const failures={deny:'access',login:'login',blocked:'restricted',stale:'changed',wrong:'mismatch',mixed:'awaitWork',switch:'other'}
  for(const [mode,status] of Object.entries(failures)){
    const {last,posted}=await run(mode)
    assert.equal(last.status,status,mode)
    assert.ok(!posted.some(p=>p.rows))
  }
  console.log('Channels offline worker: creator navigation, approval, links, drawer, child, resume, mixed and switched works passed')
}
main().catch(e=>{console.error(e);process.exitCode=1})

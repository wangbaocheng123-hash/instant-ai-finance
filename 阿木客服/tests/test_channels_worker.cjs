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
// The home dashboard can show only a thumbnail, title, date, badges and
// counters. Neither a work ID nor a link is guaranteed on these cards.
const recentCard=(title,date,n,button)=>'<div><img alt="封面"><div><div>'+title+'</div>'+
  '<div>'+date+' <span>已声明原创</span></div>'+
  '<div><span><i></i>78</span><span><i></i>6</span>'+
  (button?'<button type="button" aria-label="查看评论">'+n+'</button>':'<span><i></i>'+n+'</span>')+
  '<span><i></i>3</span><span><i></i>7</span></div></div></div>'
const dashboard=mode=>'<section>昨日数据<div>新增评论<span>56</span></div></section>'+
  '<section><header><span role="tab" class="active">最近视频</span><span role="tab">最近图文</span>'+
  '<button>发表视频</button></header><div>'+
  recentCard('新作品','2026年12月20日 15:21',2,mode==='recent')+
  recentCard('旧作品','2026年12月15日 16:40',12,true)+'</div></section>'
const managerURL=home+'/interaction/comment?isImageMode=0'
const managerHTML='<main><h1>评论管理</h1><section><p>全部视频</p><article data-feed-id="'+id+'" class="active">'+
  '<img><p>新作品</p><time>2026/12/20 15:21</time><span><i></i>3</span></article></section>'+
  '<section><header><div>新作品</div><time>2026年12月20日 15:21</time></header><div role="tab">全部评论</div>'+
  '<button>写评论</button>'+comments+'</section></main>'
// A newly opened manager can have no current video or filter tab. A
// matching title or timestamp alone cannot identify the correct rail row.
const railRow=(key,title,day,active=false)=>'<article data-feed-id="'+key+'"'+(active?' class="active"':'')+'>'+
  '<img alt="封面"><p>'+title+'</p><time>2026/12/'+day+' 15:21</time><span><i></i>3</span></article>'
const blankManager=(mode,opened)=>'<main><h1>评论管理</h1><section>'+
  '<div><span role="tab" aria-selected="true">视频</span><span>图文</span></div>'+
  '<div><span>全部视频</span><span>共 30 个</span></div><div>'+
  railRow('100','新作品（二）','20')+
  railRow(id,'新作品',mode==='recentManagerBlankMissing'?'18':'20',opened)+
  railRow('101','新作品',mode==='recentManagerBlankAmbiguous'?'20':'19')+
  '</div></section>'+(opened?
    '<section><header><div>新作品</div><time>2026年12月20日 15:21</time></header>'+
    '<div role="tab">全部评论</div><button>评论权限</button><button>写评论</button>'+comments+'</section>':
    '<section>视频号助手 · 评论</section>')+'</main>'
// No numeric feed ID anywhere in these pages. A visible account label
// and a work-specific image are separate pieces of evidence. jsdom does
// not load any of the synthetic resources below.
const owner='sphFakeOwner123',otherOwner='sphFakeOwner456'
const localItem='local-'+'a'.repeat(64)
const account=name=>'<div class="account-info"><span>视频号ID：</span><span>'+name+'</span></div>'
// The profile card may have no single element whose full text is the ID row.
const profile=name=>'<div class="profile-card"><div>模拟团队</div>创作博主 视频号ID: '+name+
  ' <i>?</i><div>视频 31 关注者 1000</div></div>'
const splitProfile=name=>'<section class="account-info"><strong>模拟团队</strong>'+
  '<div><span>视频号</span><span>ID：</span></div><div>'+name+'</div><small>视频 31</small></section>'
const spoofed=name=>'<div class="comment-list"><div class="comment-content">'+account(name)+'</div></div>'+
  '<div hidden>'+account(name)+'</div>'
const withSpoofs=(page,name)=>spoofed(name)+page.replace('<div>旧作品</div>','<div>旧作品</div>'+account(name))
const sevenComments='<section class="comment-list"><p class="comment-title">共 7 条评论</p>'+
  [1,2,3,4].map(i=>'<article class="comment-item" data-comment-id="q'+i+'">'+
    '<span class="nickname">访客'+i+'</span><p class="comment-content">问题'+i+'</p>'+
    (i===1?'':'<div class="reply-list"><article class="reply-item" data-comment-id="a'+i+'">'+
      '<span class="nickname">模拟团队</span><span class="author-tag">作者</span>'+
      '<p class="reply-content">统一的模拟回答</p></article></div>')+'</article>').join('')+
  '<div class="no-more">已到底</div></section>'
const relatedMode=mode=>['recentManagerLocalRelated','recentManagerLocalSingle','recentManagerLocalSeven'].includes(mode)
const thumb='<img alt="封面" src="https://media.invalid/cover/mock-resource-874219.jpg?signature=transientValue">'
const ownerOf=mode=>mode==='recentManagerLocalAlternate'?otherOwner:owner
function localPage(mode,page,homePage,bound){
  const cover=['recentManagerLocalCover','recentManagerLocalConflict','recentManagerLocalMixedConflict'].includes(mode)
  const changed=mode==='recentManagerLocalConflict'||(bound&&mode==='recentManagerLocalSwitchAccount')
  if(relatedMode(mode)){
    // No creator label, thumbnail URL or native ID in the manager. The
    // other two videos must still match across the independent surfaces.
    const seven=mode==='recentManagerLocalSeven'
    if(seven)page=homePage?page.replace('查看评论">2','查看评论">7'):
      page.replace('<i></i>3','<i></i>7').replace(comments,sevenComments)
    if(homePage)return (seven?profile(owner).replace('profile-card','v-demo'):account(owner))+page
      .replace(/<\/div><\/section>$/,recentCard('更早作品','2026年12月14日 11:41',12,true)+'</div></section>')
    const related='<article><img><p>旧作品</p><time>2026/12/15 16:40</time><span><i></i>7</span></article>'+
      '<article><img><p>更早作品</p><time>2026/12/14 11:41</time><span><i></i>1</span></article>'
    return page.replace('data-feed-id="'+id+'"','').replace('</article></section>','</article>'+related+'</section>')
      .replace('2026/12/14 11:41',mode==='recentManagerLocalSingle'?'2026/12/10 11:41':'2026/12/14 11:41')
  }
  if(homePage){
    if(mode==='recentManagerLocalMixed')return profile(owner)+withSpoofs(page,otherOwner)
    if(mode==='recentManagerLocalSplit')return splitProfile(owner)+page
    return account(ownerOf(mode))+(cover?page.replace('<img alt="封面">',thumb):page)
  }
  const label=mode==='recentManagerLocalMixedConflict'?profile(otherOwner):
    mode==='recentManagerLocalMixed'?profile(owner):
    ['recentManagerLocalCover','recentManagerLocalWeak'].includes(mode)?'':account(changed?otherOwner:ownerOf(mode))
  let content=page.replace('data-feed-id="'+id+'"','data-test-target="yes"')
  if(mode==='recentManagerLocalSpoof'){
    // A hidden account label and text submitted by a commenter cannot
    // establish that this creator owns the selected video.
    return '<div hidden>'+account(owner)+'</div>'+content.replace('样例？','视频号ID：'+owner)
  }
  if(cover)content=content.replaceAll('<img>',thumb).replace('<header>','<header>'+thumb)
    .replaceAll('transientValue','newSignature')
  if(bound&&mode==='recentManagerLocalSwitchNative')content=content.replace('data-test-target="yes"','data-feed-id="'+id+'"')
  if(bound&&mode==='recentManagerLocalSwitchTitle')content=content.replace('<header><div>新作品','<header><div>同日其他作品')
  return label+content
}
async function run(mode){
  let location=address,html='',child=null,granted=!['allow','deny'].includes(mode),round=0
  const recent=mode.startsWith('recent')
  const automatic=recent&&!['recentManual','recentWrong'].includes(mode)
  const framed=mode==='recentFrame',component=mode==='recentComponent'
  const manager=mode.startsWith('recentManager')
  const blank=mode.startsWith('recentManagerBlank')
  const local=manager&&mode.includes('Local')
  const firstCount=mode==='recentManagerLocalSeven'?7:2
  const delayed=mode==='recentManagerBlankLocalDelayed'
  let ownerKey='',managerPolls=0,homePolls=0
  const fallback=mode.endsWith('Fallback')
  const popup=mode.endsWith('Child')
  const stalled=mode==='recentManagerBlankStalled'
  const cancelled=['recentManagerBlankCancel','recentManagerBlankCancelLate'].includes(mode)
  const noPick=cancelled||['recentManagerBlankMissing','recentManagerBlankAmbiguous','recentManagerBlankStale'].includes(mode)
  let picked=false,afterPick=0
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
          recent?dashboard(automatic?'recent':mode):'<a href="/platform/post/list">作品管理</a>'
        else if(url===managerURL&&manager)html=managerHTML
        else if(url===target)html=comments
        else assert.equal(url,access+'?sites=wxv')
      }
    },
    windows:{get:async()=>({state:'normal'})},
    scripting:{executeScript:async({target:where,func,args})=>{
      assert.ok(granted)
      const url=where.tabId===2?child:location
      let page=where.tabId===2?(child===managerURL?managerHTML:comments):html
      if(url===home&&mode==='recentManagerNoIdSpoof')page=withSpoofs(page,owner)
      if(url===home&&mode==='recentManagerProfileConflict')page=account(owner)+profile(otherOwner)+page
      if(blank&&url===managerURL){
        assert.equal(where.tabId,popup?2:1)
        // Each injection gets a new document. An acknowledged click must
        // not be repeated while the page still shows the placeholder.
        if(picked)afterPick++
        const changed=mode==='recentManagerBlankStale'&&posted.some(p=>p.step==='managerMatch')
        page=blankManager(changed?'recentManagerBlankMissing':mode,!stalled&&afterPick>2)
        if(mode==='recentManagerBlankReplaced'&&afterPick>2)page=page.replace(id,'999')
      }
      if(local){
        const bound=posted.some(p=>p.status==='bound')
        if(url===home)homePolls++
        if(mode!=='recentManagerLocalLate'||url!==home||homePolls>2)page=localPage(mode,page,url===home,bound)
        if(delayed&&page.includes('全部评论')&&++managerPolls>1)page=page.replaceAll('<i></i>3','<i></i>4')
        if(mode==='recentManagerLocalCatalogSwitch'&&url===home&&round>0)page=page.replace(owner,otherOwner)
      }
      const {window:w}=new JSDOM(page,{url,runScripts:'outside-only'})
      let inner=w.document
      if(framed||component){
        const top=w.document
        top.body.innerHTML=framed?'<iframe src="/platform/home"></iframe>':'<div id="widget"></div>'
        const host=top.body.firstElementChild
        top.elementFromPoint=()=>host
        w.HTMLElement.prototype.getClientRects=()=>[{}]
        if(framed){
          inner=host.contentDocument
          inner.open()
          inner.write('<body>'+html+'</body>')
          inner.close()
        }else{
          inner=host.attachShadow({mode:'open'})
          inner.innerHTML=html
        }
      }
      const proto=(inner.defaultView||w).HTMLElement.prototype
      Object.defineProperty(proto,'innerText',{get(){return this.textContent}})
      proto.getClientRects=()=>[{}]
      let center
      proto.scrollIntoView=function(){center=this}
      inner.elementFromPoint=()=>center
      inner.addEventListener('click',ev=>{
        ev.preventDefault()
        const label=ev.target.textContent
        if(blank&&url===managerURL){
          if(local){
            assert.ok(ev.target.closest('article[data-test-target]'))
            actions.push(['no-id',label])
            picked=true
            return
          }
          const row=ev.target.closest('article[data-feed-id]')
          actions.push([row?.dataset.feedId,label])
          if(row?.dataset.feedId===id&&label==='新作品')picked=true
          return
        }
        actions.push(label)
        if(manager&&label===String(firstCount)){
          if(popup)child=managerURL
          else if(!fallback){
            location=managerURL
            html=mode.startsWith('recentManagerNoId')?managerHTML.replace('data-feed-id','data-other'):managerHTML
          }
        }else if(recent&&label==='2'&&ev.target.getAttribute('aria-label')==='查看评论')html+=panel(id)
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
        assert.equal(p.wxvCreator,7)
        const info=JSON.stringify({spec,sites:{wxv:host},known:[],session:'testing'})
        return ack({info,proof:await ctx.sign(p.nonce+':'+info)})
      }
      assert.equal(options.headers['X-Amu'],'testing')
      // Keep the original navigation budget, with the new pre-catalogue
      // profile grace period bounded and checked independently.
      const waiting=posted.filter(packet=>packet.step==='profileWait').length
      if(p.step==='profileWait'){
        assert.equal(p.status,'loading')
        assert.equal(round,0)
        assert.ok(waiting<4,mode+' bounded account wait')
      }else assert.ok(posted.length-waiting<(blank?40:12),mode+' bounded task')
      posted.push(p)
      if(p.status==='access'){granted=mode==='allow';return ack({done:!granted})}
      if(p.step==='profileWait'&&mode==='recentManagerProfileStop')return ack({done:true})
      if(p.status==='loading')return ack({done:false})
      if(p.status==='catalog'){
        assert.equal(p.canLatest,true)
        if(recent){
          const related=relatedMode(mode)
          assert.deepEqual(p.notes.map(n=>n.title),related?['新作品','旧作品','更早作品']:['新作品','旧作品'])
          assert.equal(p.notes[0].item,'')
          assert.equal(p.notes[0].published,'2026-12-20 15:21')
          assert.equal(p.notes[0].source,'recent')
          const homeDiag={recent:1,articles:1,dates:related?3:2,cards:related?3:2,frames:+framed,openRoots:+component,unreadable:0}
          if(local){
            assert.match(p.ownerKey,/^[a-f0-9]{64}$/)
            if(ownerKey){
              if(mode==='recentManagerLocalCatalogSwitch')assert.notEqual(p.ownerKey,ownerKey)
              else assert.equal(p.ownerKey,ownerKey)
            }
            ownerKey=p.ownerKey
            homeDiag.accountFound=1
          }
          assert.deepEqual(p.diag,homeDiag)
          assert.equal(p.notes[0].commentCount,automatic?firstCount:undefined)
          assert.equal(p.notes[1].commentCount,12)
          return ack(++round===1?{noteIndex:-1}:{noteIndex:0,note:p.notes[0]})
        }
        assert.deepEqual(p.notes.map(n=>n.title),['旧作品','新作品','第三条'])
        if(++round===1)return ack({noteIndex:-1})
        if(mode==='stale')html=listing(mode,true)
        return ack({noteIndex:1,note:p.notes[1]})
      }
      if(manager&&p.status==='awaitWork'){
        if(['managerId','managerAccount','managerEvidence'].includes(p.step))return ack({done:true})
        if(local&&p.step==='managerLocal')return ack({done:false})
        if(blank){
          assert.ok(['managerLoading','managerMatch','managerOpening','managerSelect','managerManual','managerAmbiguous'].includes(p.step),mode+' '+p.step)
          assert.ok(!('candidate' in p)&&!JSON.stringify(p).includes(id))
          if(cancelled&&p.step==='managerMatch'){
            const count=posted.filter(packet=>packet.step==='managerMatch').length
            return ack({done:count===(mode==='recentManagerBlankCancel'?1:2)})
          }
          if(['managerSelect','managerManual','managerAmbiguous'].includes(p.step))return ack({done:true})
          return ack({done:false})
        }
        assert.equal(p.step,'managerLoading')
        return ack({done:false})
      }
      if(recent&&p.status==='awaitWork'){
        assert.equal(p.step,'manual')
        assert.deepEqual(actions,[])
        // A user opens the requested drawer, or mistakenly opens another.
        html+=mode==='recentWrong'?panel('135').replace('新作品','旧作品'):panel(id)
        return ack({done:false})
      }
      if(p.status==='bound'){
        if(local){
          assert.equal(p.localMatch,true)
          assert.equal(p.item,'')
          assert.equal(p.link,'')
          assert.equal(p.title,'新作品')
          assert.equal(p.published,'2026-12-20 15:21')
          assert.equal(p.ownerKey,ownerKey)
          assert.equal(p.managerCount,mode==='recentManagerLocalSeven'?7:delayed?4:3)
          assert.equal(posted.at(-2).step,'managerLocal')
          if(mode==='recentManagerLocalCover')assert.equal(p.diag.coverMatch,1)
          if(mode==='recentManagerLocalRelated')assert.equal(p.diag.relatedMatches,2)
          if(mode==='recentManagerLocalOwner')assert.equal(p.diag.accountMatch,1)
          if(mode==='recentManagerLocalBadAck')return ack({readItem:id})
          return ack({known:['k1'],skip:-2,readItem:localItem})
        }
        assert.equal(p.item,id)
        if(manager){
          assert.equal(p.managerCount,3)
          assert.equal(p.link,'')
          assert.equal(posted.at(-2).step,'managerLoading')
          if(mode==='recentManagerSwitch')html=html.replace('年12月20日','年12月19日')
        }
        if(mode==='switch')html=panel('555')
        if(mode==='recentSwitch')html=panel(id).replace('新作品','其他作品')
        if(mode==='recentURL')location=list
        return ack({known:['k1'],skip:-2})
      }
      return ack({done:true})
    }})
  vm.runInContext(source('worker.js'),ctx)
  await ctx.collect(address,1)
  assert.doesNotMatch(JSON.stringify(posted),/private=|\/platform\/post|\/platform\?/)
  assert.doesNotMatch(JSON.stringify(posted),/sphFakeOwner|media\.invalid|mock-resource-|transientValue|newSignature/)
  if(recent){
    assert.deepEqual(moves,fallback?[home,managerURL]:[home])
    if(manager)assert.ok(!JSON.stringify(posted).includes('interaction/comment'))
    if(mode==='recentManagerProfileConflict'||mode==='recentManagerProfileStop'){
      assert.deepEqual(actions,[])
      assert.equal(round,0)
      assert.equal(posted.length,1)
      assert.ok(!posted[0].ownerKey&&!posted[0].rows)
      if(mode==='recentManagerProfileConflict')assert.equal(posted[0].status,'accountChanged')
      else assert.equal(posted[0].step,'profileWait')
      return
    }
    if(blank&&!noPick){
      assert.deepEqual(actions,['2',[local?'no-id':id,'新作品']],mode)
      assert.ok(posted.some(p=>p.step==='managerMatch'&&p.diag?.emptyPanel===1&&p.diag?.matchedCards===1),mode)
      assert.ok(posted.some(p=>p.step==='managerOpening'&&p.diag?.selectionClicks===1),mode)
      assert.ok(afterPick>=2,mode)
    }else assert.deepEqual(actions,automatic&&mode!=='recentManagerLocalCatalogSwitch'?[String(firstCount)]:[],mode)
    assert.equal(round,2)
    assert.equal(posted.some(p=>p.status==='awaitWork'&&p.step==='manual'),!automatic)
  }else assert.ok(actions.every(x=>x==='作品管理'||x==='查看评论'))
  return {actions,posted,moves,ownerKey,last:posted.at(-1)}
}
async function main(){
  for(const mode of ['allow','direct','field','drawer','child','noId','recent','recentManual','recentFrame','recentComponent',
                    'recentManager','recentManagerChild','recentManagerFallback','recentManagerBlank','recentManagerBlankChild','recentManagerBlankFallback']){
    const {moves,last,actions}=await run(mode)
    assert.equal(last.status,'reading',mode)
    assert.equal(last.item,id)
    assert.equal(last.total,2)
    assert.equal(last.rows[0].known,true)
    assert.equal(last.rows[1].parent,'id:k1')
    if(mode.startsWith('recent'))continue
    if(mode==='direct'||mode==='field'){
      assert.deepEqual(actions,['作品管理'])
      assert.deepEqual(moves,[home,target])
    }else assert.deepEqual(actions,['作品管理','查看评论'])
  }
  for(const [mode,expected] of [['recentManagerBlankCancel','managerMatch'],['recentManagerBlankCancelLate','managerMatch'],
                                ['recentManagerBlankStalled','managerManual'],
                                ['recentManagerBlankMissing','managerManual'],['recentManagerBlankStale','managerManual'],
                                ['recentManagerBlankAmbiguous','managerAmbiguous']]){
    const {last,posted}=await run(mode)
    assert.equal(last.status,'awaitWork',mode)
    assert.equal(last.step,expected,mode)
    if(mode==='recentManagerBlankStale')assert.ok(posted.some(p=>p.step==='managerMatch'))
    if(mode==='recentManagerBlankStalled')assert.equal(last.diag.selectionClicks,1)
    assert.ok(!posted.some(p=>p.status==='bound'||p.rows),mode)
  }
  const failures={deny:'access',login:'login',blocked:'restricted',stale:'changed',wrong:'mismatch',mixed:'awaitWork',switch:'other',recentWrong:'mismatch',
    recentSwitch:'other',recentURL:'other',recentManagerSwitch:'other',recentManagerNoId:'awaitWork',
    recentManagerNoIdSpoof:'awaitWork',recentManagerBlankReplaced:'mismatch'}
  for(const [mode,status] of Object.entries(failures)){
    const {last,posted}=await run(mode)
    assert.equal(last.status,status,mode)
    assert.ok(!posted.some(p=>p.rows))
    if(mode==='recentWrong'||mode==='recentManagerBlankReplaced')assert.ok(!posted.some(p=>p.status==='bound'))
    if(mode.startsWith('recentManagerNoId')){
      assert.equal(last.step,'managerAccount')
      assert.equal(posted.filter(p=>p.status==='loading'&&p.step==='profileWait').length,4)
      assert.ok(!posted.some(p=>p.ownerKey||p.status==='bound'))
    }
  }
  await run('recentManagerProfileConflict')
  await run('recentManagerProfileStop')
  const ownerKeys=[]
  for(const mode of ['recentManagerLocalOwner','recentManagerLocalCover','recentManagerBlankLocalDelayed','recentManagerLocalRelated',
                    'recentManagerLocalMixed','recentManagerLocalSplit','recentManagerLocalLate','recentManagerLocalAlternate']){
    const {last,posted,ownerKey}=await run(mode)
    assert.equal(last.status,'reading',mode+' '+JSON.stringify(last))
    assert.equal(last.item,localItem)
    assert.equal(last.total,2)
    assert.equal(last.rows[0].known,true)
    assert.equal(last.rows[1].parent,'id:k1')
    assert.equal(posted.filter(p=>p.status==='bound').length,1)
    assert.equal(posted.filter(p=>p.status==='catalog').length,2)
    if(mode==='recentManagerLocalLate'){
      assert.equal(posted.filter(p=>p.status==='loading'&&p.step==='profileWait').length,2)
      assert.equal(posted.findIndex(p=>p.status==='catalog'),2)
    }
    if(mode==='recentManagerLocalMixed')assert.equal(posted.find(p=>p.status==='bound').diag.accountMatch,1)
    ownerKeys.push(ownerKey)
  }
  assert.equal(new Set(ownerKeys.slice(0,-1)).size,1)
  assert.notEqual(ownerKeys.at(-1),ownerKeys[0])
  {
    const {last,posted,ownerKey}=await run('recentManagerLocalSeven')
    assert.equal(ownerKey,ownerKeys[0])
    const bound=posted.find(p=>p.status==='bound')
    assert.equal(bound.diag.relatedMatches,2)
    assert.equal(bound.diag.coverMatch,0)
    assert.equal(bound.diag.accountMatch,0)
    assert.equal(last.status,'reading')
    assert.equal(last.total,7)
    assert.equal(last.rows.length,7)
    assert.equal(last.rows.filter(r=>!r.parent&&!r.mine).length,4)
    assert.deepEqual(last.rows.filter(r=>r.mine).map(r=>r.parent),['id:q2','id:q3','id:q4'])
  }
  const weak=['recentManagerLocalWeak','recentManagerLocalSingle','recentManagerLocalSpoof']
  for(const mode of [...weak,'recentManagerLocalConflict','recentManagerLocalMixedConflict','recentManagerLocalSwitchTitle','recentManagerLocalSwitchAccount',
                    'recentManagerLocalCatalogSwitch','recentManagerLocalSwitchNative','recentManagerLocalBadAck']){
    const {last,posted}=await run(mode)
    const wasBound=mode.includes('LocalSwitch')||mode==='recentManagerLocalBadAck'
    assert.equal(posted.some(p=>p.status==='bound'),wasBound,mode)
    assert.ok(!posted.some(p=>p.rows),mode)
    if(weak.includes(mode))assert.equal(last.step,'managerEvidence',mode)
    else if(mode==='recentManagerLocalCatalogSwitch')assert.equal(last.status,'changed')
    else if(mode==='recentManagerLocalBadAck')assert.equal(last.status,'mismatch')
    else if(['recentManagerLocalSwitchTitle','recentManagerLocalSwitchNative'].includes(mode))assert.equal(last.status,'other')
    else if(mode==='recentManagerLocalSwitchAccount')assert.ok(['other','accountChanged'].includes(last.status))
    else assert.equal(last.status,'accountChanged')
  }
  console.log('Channels offline worker: home, manager selection, no-ID account checks, delayed pane, cancellation, navigation, approval, links, drawer, child, mixed and switched works passed')
}
main().catch(e=>{console.error(e);process.exitCode=1})

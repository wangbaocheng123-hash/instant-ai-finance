importScripts('pair.js','scan.js')
const hex = array => Array.from(new Uint8Array(array),b=>b.toString(16).padStart(2,'0')).join('')
async function sign(text) {
  const utf = new TextEncoder()
  const key = await crypto.subtle.importKey('raw',utf.encode(amuPair),{name:'HMAC',hash:'SHA-256'},false,['sign'])
  return hex(await crypto.subtle.sign('HMAC',key,utf.encode(text)))
}
// Keep URLs with login/share parameters in the browser. The desktop validates
// these public work links again and limits them to the user's platform choice.
function tabLink(site,page){
  if(page.username||page.password)return ''
  const path=page.pathname.replace(/\/$/,''), params=page.searchParams
  if(site==='dy'){
    const modal=params.get('modal_id')
    if(modal)return /^\d{5,24}$/.test(modal)?page.origin+'/video/'+modal:''
    if(/^\/(video|note)\/\d{5,24}$/.test(path))return page.origin+path
  }
  if(site==='xhs'){
    const item=path.match(/^\/(?:explore|discovery\/item|search_result|user\/profile\/[\w-]{1,100})\/([0-9a-f]{16,32})$/i)?.[1]
    if(item)return page.origin+'/explore/'+item.toLowerCase()
  }
  if(site==='bili' && /^\/video\/(?:BV[A-Za-z0-9]{10}|av\d{1,24})$/.test(path))return page.origin+path
  if(site==='wxv' && path==='/web/pages/feed'){
    const keys=['objectId','feedId'].filter(k=>params.has(k))
    if(keys.length===1 && params.getAll(keys[0]).length===1 && /^\d{1,24}$/.test(params.get(keys[0])))
      return page.origin+path+'?'+keys[0]+'='+params.get(keys[0])
  }
  return ''
}

async function requireSites(sites,tabId,url,post){
  const optional=chrome.runtime.getManifest().optional_host_permissions||[]
  const missing=[]
  for(const [id,host] of Object.entries(sites)){
    const origins=['https://'+host+'/*']
    if(optional.includes(origins[0])&&!await chrome.permissions.contains({origins}))missing.push(id)
  }
  if(!missing.length)return url
  // Only the user's click on an extension-owned page can grant an optional host.
  const access=chrome.runtime.getURL('access.html')+'?sites='+missing.join(',')
  if((await chrome.tabs.get(tabId)).url!==url){await post({status:'other'});return ''}
  await chrome.tabs.update(tabId,{url:access})
  while(true){
    const ack=await post({status:'access'})
    if(ack.done)return ''
    await new Promise(ok=>setTimeout(ok,750))
    let tab
    try{tab=await chrome.tabs.get(tabId)}
    catch{await post({status:'closed'});return ''}
    if(tab.url!==access){
      if(tab.pendingUrl===access)continue
      await post({status:'other'});return ''
    }
    if(await chrome.permissions.contains({origins:missing.map(id=>'https://'+sites[id]+'/*')}))return access
  }
}

async function collect(url,tabId) {
  let session = ''
  async function post(data) {
    const headers = {'Content-Type':'application/json'}
    if (session) headers['X-Amu']=session
    const res=await fetch(url,{method:'POST',redirect:'error',credentials:'omit',headers,body:JSON.stringify(data)})
    if (!res.ok) throw Error('Disconnected')
    return res.json()
  }
  const nonce = hex(crypto.getRandomValues(new Uint8Array(32)))
  const packet = await post({nonce,latest:1,sites:1,creator:2,wxvCreator:7,biliAuthor:1,proof:await sign('hello:'+url+':'+nonce)})
  if (packet.proof!==await sign(nonce+':'+packet.info)) return
  const task=JSON.parse(packet.info)
  const spec=task.spec
  session=task.session
  if (spec.latest===true && spec.platform==='dy')return collectLatest(tabId,url,post)
  const sites=task.sites
  if(!sites||!Object.keys(sites).length)return
  if((await chrome.tabs.get(tabId)).url!==url)return post({status:'other'})
  if(spec.creator){
    const required=spec.platform==='wxv'?'channels.weixin.qq.com':'creator.xiaohongshu.com'
    const valid=spec.platform==='wxv'?sites.wxv===required&&Object.keys(sites).length===1&&spec.url==='https://'+required+'/platform':
      spec.platform==='xhs'&&sites.creator===required
    if(!valid||!chrome.runtime.getManifest().optional_host_permissions?.includes('https://'+required+'/*'))
      return post({status:'legacy'})
  }
  const launch=await requireSites(sites,tabId,url,post)
  if(!launch)return
  if(spec.creator&&spec.platform==='wxv')return collectWxv(tabId,launch,post).catch(()=>post({status:'error'}))
  if(spec.creator)return collectNotes(tabId,launch,post).catch(()=>post({status:'error'}))
  if (spec.platform==='tabs') {
    const patterns=Object.values(sites).map(h=>'https://'+h+'/*')
    const tabs=await chrome.tabs.query({url:patterns})
    const works=[]
    for (const t of tabs) {
      if(!t.url)continue
      const page=new URL(t.url)
      const site=Object.keys(sites).find(k=>page.origin==='https://'+sites[k])
      const link=site&&tabLink(site,page)
      if(link)works.push({url:link,title:(t.title||'').slice(0,90)})
    }
    if((await chrome.tabs.get(tabId)).url!==launch)return post({status:'other'})
    await post({status:'tabs',works})
    const current=await chrome.tabs.get(tabId)
    if(current.url===launch)await chrome.tabs.remove(tabId)
    return
  }
  const src=new URL(spec.url)
  if(src.origin!=='https://'+sites[spec.platform] || tabLink(spec.platform,src)!==spec.canonical)
    return post({status:'other'})
  // Use only the tab that was opened for this task. Website credentials remain in the browser.
  const {item,platform}=spec
  let target=spec.url
  if(platform==='xhs' && !src.searchParams.has('xsec_token')) {
    const tabs=await chrome.tabs.query({url:[src.origin+'/*']})
    for(const t of tabs){
      if(!t.url)continue
      const page=new URL(t.url)
      if(tabLink(platform,page)!==spec.canonical||!page.searchParams.has('xsec_token'))continue
      for(const k of ['xsec_token','xsec_source'])if(page.searchParams.has(k))src.searchParams.set(k,page.searchParams.get(k))
      target=src.href
      break
    }
  }
  if ((await chrome.tabs.get(tabId)).url!==launch)return post({status:'other'})
  await chrome.tabs.update(tabId,{url:target,muted:true})
  return readWork(tabId,launch,src.origin,platform,item,{skip:-1,known:task.known||[]},post)
}

async function readWork(tabId,launch,origin,platform,item,state,post,creator=false,bound=null){
  for (;;) {
    await new Promise(ok=>setTimeout(ok,state.delay || 450))
    let data
    try {
      const tab=await chrome.tabs.get(tabId)
      const win=await chrome.windows.get(tab.windowId)
      if(win.state==='minimized') data={status:'minimized'}
      else if(tab.status==='loading' || tab.url===launch) data={status:'loading'}
      else if(!tab.url)data={status:'login'}
      else if(new URL(tab.url).origin!==origin)data={status:'other'}
      else if(bound&&tab.url!==bound.url)
        data={status:/\/(?:login|verify|captcha)(?:\/|$)/.test(new URL(tab.url).pathname)?'login':'other'}
      else if(creator&&platform==='xhs'&&tabLink('xhs',new URL(tab.url))!==origin+'/explore/'+item)
        data={status:/^\/(?:login|verify|captcha)(?:\/|$)/.test(new URL(tab.url).pathname)?'login':'other'}
      else {
        const spec=creator&&platform==='wxv'?{item:bound.local?'':item,platform,creator:true,expectedTitle:bound.title,
          expectedPublished:bound.published,requireTitle:bound.requireTitle,catalogue:bound.catalogue,
          allowLocal:bound.local,localRead:bound.local}:{item,platform}
        const [reply]=await chrome.scripting.executeScript({target:{tabId},func:amuScan,args:[spec,state]})
        data=reply.result || {status:'error'}
        if(bound&&(await chrome.tabs.get(tabId)).url!==bound.url)data={status:'other'}
        if(bound?.local&&data.status==='reading'&&data.localMatch!==true)data={status:'other'}
      }
    } catch {
      try { await chrome.tabs.get(tabId); data={status:'retry'} }
      catch { data={status:'closed'} }
    }
    data.reader=2
    if(creator)data.item=item
    state=await post(data)
    if(state.done) break
  }
}

function amuWxvCatalog(state={}){
  const topPage=new URL(location.href),origin='https://channels.weixin.qq.com'
  const diag={recent:0,articles:0,dates:0,cards:0,frames:0,openRoots:0,unreadable:0}
  const result=(status,step)=>['loading','uncertain','noCards'].includes(status)?{status,step,diag}:{status,step}
  const own=u=>u.origin===origin&&!u.username&&!u.password
  const creator=u=>/^\/platform(?:\/(?:home|index|(?:post|content|video|feed|work|comment|manage)(?:\/(?:detail|comments?|list|manage|published|post|video|index|\d+)){0,2}))?\/?$/.test(u.pathname)&&
    ![...u.searchParams.keys()].some(k=>/^action$/i.test(k))
  const auth=u=>/\/(?:login|captcha|verify)(\/|$)/i.test(u.pathname)
  if(!own(topPage))return result('wrongPage','domain')
  if(auth(topPage))return result('login','login')
  if(topPage.pathname!=='/'&&!creator(topPage))return result('wrongPage','creator')
  const style=e=>e.ownerDocument.defaultView.getComputedStyle(e)
  const rendered=new WeakMap()
  const shown=e=>{
    if(!e)return true
    if(!rendered.has(e)){
      const css=style(e)
      rendered.set(e,css.visibility!=='hidden'&&css.display!=='none'&&css.opacity!=='0'&&
        css.contentVisibility!=='hidden'&&shown(e.parentElement))
    }
    return rendered.get(e)
  }
  const visible=e=>e?.isConnected&&e.getClientRects().length&&!e.closest('[hidden],[aria-hidden="true"],[inert]')&&shown(e)
  const all=(p,s)=>Array.from(p.querySelectorAll(s)).filter(visible)
  const text=e=>(e?.innerText??e?.textContent??'').replace(/\s+/g,' ').trim()
  const compact=e=>text(e).replace(/\s/g,'')
  const first=(p,s)=>all(p,s)[0]
  // Each visible creator document or open component is a separate list.
  // Never inspect a foreign frame, load a URL from it or merge its counters.
  const surfaces=[{root:document,page:topPage}]
  let busy=false
  for(const {root,page} of surfaces){
    if(surfaces.length>48)return result('uncertain','multipleLists')
    const gates=all(root,'[role=dialog],[role=alert],.weui-dialog,.login-panel,.login-box,.tips,.empty,.error-page,.permission-tips,.verify-box')
    if(first(root,'.login-container,.login-mask,.login-dialog,.login-qrcode,.scan-login,#captcha_container,.verify-mask,iframe[src*="captcha"]')||
       gates.some(e=>/登录|扫码|安全验证|滑块|验证码|安全检查/.test(text(e))))return result('login','login')
    if(gates.some(e=>/访问受限|暂时无法访问|操作频繁|没有权限|无权访问|权限不足|账号异常|帐号异常|访问异常|无权限|限制访问/.test(text(e))))
      return result('restricted','restricted')
    if(first(root,'[aria-busy=true],.loading-mask,.weui-loading-mask,.el-loading-mask'))busy=true
    for(const el of root.querySelectorAll('*')){
      if(el.shadowRoot&&visible(el)){
        surfaces.push({root:el.shadowRoot,page})
        diag.openRoots++
      }
      if(el.localName!=='iframe'||!visible(el))continue
      diag.frames++
      try{
        if(!el.getAttribute('src')||el.hasAttribute('srcdoc')||el.hasAttribute('sandbox')){diag.unreadable++;continue}
        const src=new URL(el.src)
        if(own(src)&&auth(src))return result('login','login')
        if(!own(src)||!creator(src)){diag.unreadable++;continue}
        const child=el.contentDocument
        if(child){
          const url=new URL(child.location.href)
          if(own(url)&&auth(url))return result('login','login')
          if(own(url)&&creator(url)){
            surfaces.push({root:child,page:url})
            continue
          }
        }
      }catch{}
      diag.unreadable++
    }
  }
  if(busy)return result('loading','listBusy')
  const rowSel='table tbody tr,[role=row],.feed-item,.feed_item,.feedItem,.feed-list-item,.post-item,.post-list-item,.video-item,.video-card,.work-item,.work-card,.content-list-item,[data-role="feed-item"],[data-role="work-item"],[data-role="video-item"]'
  const bad='input,textarea,form,[form],[contenteditable=true],[disabled],[aria-disabled=true],button[type=submit],button[type=reset],.delete,.edit,.publish,.reply,.like'
  const danger=/编辑|删除|撤回|撤销|下架|发表作品|发布作品|发表视频|发布视频|发表评论|发布评论|回复|点赞|设为|取消|分享|推广|置顶|提交|发送|新建|上传|写评论/
  const safeLink=(e,nav)=>{
    const a=e.closest('a')
    if(!a)return true
    if(a.hasAttribute('download')||!a.getAttribute('href')||nav&&a.target==='_blank')return false
    let url
    try{url=new URL(a.href,page)}catch{return false}
    if(url.origin!==origin||url.username||url.password||url.hash||/edit|delete|publish(?!ed)|upload|remove|like|reply|create|revoke|submit|action=/i.test(url.pathname+url.search))return false
    if(nav)return /^\/platform\/(?:post|content|video|feed|work|manage)(?:\/(?:list|manage|post|video|published|index))?\/?$/.test(url.pathname)
    return /^\/web\/pages\/feed\/?$|^\/platform\/(?:post|content|video|feed|work|comment)(?:\/(?:detail|comments?|list|manage|\d+)){0,2}\/?$/.test(url.pathname)
  }
  const permitted=(e,nav=false)=>visible(e)&&!e.closest(bad)&&!e.querySelector(bad+',a,button')&&
    !danger.test([text(e),e.getAttribute('aria-label'),e.title].join(' '))&&safeLink(e,nav)&&
    !/edit|delete|submit|reply|like-btn|btn-like|remove|publish-btn|btn-publish/i.test(String(e.className))
  const click=(e,nav=false)=>{
    if(!permitted(e,nav))return false
    e.scrollIntoView({block:'center',behavior:'instant'})
    const r=e.getBoundingClientRect()
    let target=e,x=r.left+r.width/2,y=r.top+r.height/2
    // A drawer or login overlay can cover a frame or a component from
    // outside. Check the hit at every boundary before a read-only click.
    while(target){
      const parent=target.getRootNode()
      const hit=parent.elementFromPoint?.(x,y)
      if(!hit||!target.contains(hit)||hit.closest(bad))return false
      if(parent.host){target=parent.host;continue}
      target=parent.defaultView?.frameElement
      if(target){
        const box=target.getBoundingClientRect()
        x+=box.left+target.clientLeft
        y+=box.top+target.clientTop
      }
    }
    if(!permitted(e,nav)||typeof e.click!=='function')return false
    e.click()
    return true
  }
  const selected=e=>!!e.closest('.active,.selected,.is-active,.tab-active,.current,.ant-tabs-tab-active,.weui-desktop-tab__nav__item_current,[aria-selected=true],[aria-current=page]')
  const published=/^已(?:发布|发表|公开)(?:[（(]?[\d,]+[)）]?)?$/
  const management=/^(?:作品|内容|视频)管理$/
  const heading='h1,h2,h3,.page-title,.list-title'
  const tabSel='button,a,[role=tab],.tab-item,li'
  const recentLabel=/^最近(视频|图文)(?:[（(]?[\d,]+[）)]?)?$/
  const homePath=/^\/(?:platform(?:\/(?:home|index))?\/?)?$/
  const titleSel='.video-title,.feed-title,.feed-desc,.feed_desc,.feed-description,.video-desc,.video-name,.post-title,.post-desc,.work-title,.content-title,[data-role=title],.title,.desc,.description'
  const describe=({root,page})=>{
    const navs=all(root,'a[href],[role=tab],[role=menuitem],.tab-item,.weui-desktop-tab__nav__item,.menu-item,.el-tabs__item,.ant-tabs-tab,.weui-desktop-menu__name,nav button,[role=navigation] button,[role=menu] button,aside button')
      .filter(e=>!e.closest(rowSel+',article,form,[role=dialog],.comment-list'))
    const tabs=navs.filter(e=>published.test(compact(e)))
    const headers=all(root,heading).map(compact)
    const active=tabs.some(selected)||headers.some(s=>/^已(?:发布|发表)(?:的)?(?:视频|作品)$/.test(s))
    const managed=active||navs.some(e=>selected(e)&&management.test(compact(e)))||
      headers.some(s=>/^(?:作品|内容|视频)(?:管理|列表)$/.test(s))||
      /^\/platform\/(?:post|feed|video|content|work)\/(?:list|manage|published)\/?$/.test(page.pathname)&&
        !!first(root,rowSel+',.no-data,.empty-tip,[data-role=empty]')
    const recent=[],articles=[]
    if(homePath.test(page.pathname)){
      // Prefer semantic tab controls. Do not treat a work with the same
      // title as a tab, or promote a whole section wrapped in a list item.
      const labels=Array.from(root.querySelectorAll('*')).filter(e=>
        recentLabel.test((e.textContent||'').replace(/\s/g,''))&&visible(e)&&
        !e.closest(rowSel+',form,[role=dialog],.comment-list,[role=tabpanel]')&&recentLabel.test(compact(e)))
      for(const label of labels){
        if(labels.some(e=>e!==label&&label.contains(e)))continue
        const control=label.closest(tabSel)
        const tab=control&&recentLabel.test(compact(control))?control:label
        if(!tab.matches('button,[role=tab],.tab-item')&&!tab.closest('header,nav,[role=tablist]')&&
           tab.closest('article,aside,.work-title,.video-title,.feed-title,[data-role=title]'))continue
        const group=compact(tab).startsWith('最近视频')?recent:articles
        if(!group.includes(tab))group.push(tab)
      }
    }
    diag.recent+=recent.length
    diag.articles+=articles.length
    const rank=recent.length||managed||tabs.length?2:navs.some(e=>management.test(compact(e)))?1:0
    return {root,page,navs,tabs,active,managed,recent,articles,rank}
  }
  const candidates=surfaces.map(describe)
  const best=Math.max(...candidates.map(s=>s.rank))
  const choices=candidates.filter(s=>s.rank===best)
  if(!best)return result('loading',diag.unreadable?'frameUnavailable':diag.articles?'recentLabels':'management')
  if(choices.length!==1)return result('loading','multipleLists')
  const {root,page,navs,tabs,active,managed,recent,articles}=choices[0]
  const navigate=(choices,marker)=>{
    if(state.open)return result('changed','sectionChanged')
    if(state.navigation?.includes(marker))return result('loading',marker)
    const choicesSafe=choices.filter(e=>permitted(e,true))
    if(choicesSafe.length===1&&click(choicesSafe[0],true))return {status:'loading',step:marker,navigation:marker,diag}
    return result('uncertain','navigation')
  }
  const stamp=value=>{
    const m=value.replace(/\s*已声明原创\s*$/,'').match(/^(?:(?:发布|发表)(?:于|时间)?\s*[:：]?\s*)?(20\d\d)[./年-](\d{1,2})[./月-](\d{1,2})日?\s+(\d{1,2}):(\d{2})(?::(\d{2}))?$/)
    if(!m)return ''
    const [,y,mo,d,h,mi,s]=m,t=new Date(Date.UTC(+y,mo-1,+d,+h,+mi,+(s||0)))
    const valueISO=y+'-'+mo.padStart(2,'0')+'-'+d.padStart(2,'0')+' '+h.padStart(2,'0')+':'+mi+(s?':'+s:'')
    return t.toISOString().replace('T',' ').startsWith(valueISO)?valueISO:''
  }
  // The creator home has its own published-video list, separate from
  // management, the account-wide daily totals and the neighbouring posts tab.
  const clockSel='.publish-time,.post-time,.publish_time,.published-at,.feed-publish-time,[data-role=publish-time],time,.date,.time'
  const homeCards=()=>{
    if(!recent.length)return null
    const prefer=group=>{
      const tabs=group.filter(e=>e.matches('[role=tab],button,.tab-item')||e.closest('[role=tablist],header,nav'))
      return tabs.length?tabs:group
    }
    const video=prefer(recent),post=prefer(articles)
    if(video.length!==1||post.length>1)return {pause:result('loading','recentLabels')}
    const current=video[0],other=post[0]
    const marked=e=>e&&(selected(e)||[e,e.parentElement].some(n=>n&&
      [...n.classList].some(c=>/(?:^|[-_])(?:active|selected|current)$/i.test(c))))
    if(!other&&!marked(current)&&!current.matches('h2,h3,h4'))return {pause:result('loading','recentLabels')}
    const switched=state.navigation?.includes('recent')
    if(marked(other)||current.getAttribute('aria-selected')==='false'||other&&!marked(current)&&!switched){
      const bar=current.closest('header,nav,[role=tablist]')
      if(!current.matches('button,a,[role=tab],.tab-item')&&!(bar&&other&&bar.contains(other)))
        return {pause:result('loading','recentLabels')}
      return {pause:navigate([current],'recent')}
    }
    // Stay within the selected panel even when it contains no cards yet.
    // In particular, dates from a neighbouring recommendation feed or
    // the articles tab must not become candidates for "latest video".
    const pending={pause:result('loading','recentCards')}
    const group=current.closest('section,article,main,[role=region]')||root
    const controls=current.getAttribute('aria-controls')
    const panels=all(group,'[role=tabpanel]')
    const linked=panels.filter(p=>current.id&&p.getAttribute('aria-labelledby')===current.id)
    const panel=controls?root.getElementById(controls):linked.length===1?linked[0]:null
    if(controls&&(!visible(panel)||!group.contains(panel))||panels.length&&!panel)return pending
    const area=panel||group
    // Limit extraction to a single block containing the tab and its cards.
    // Site builds may use generated class names. Locate the date line first,
    // then the nearest one-work ancestor with a title and media or metrics.
    const cardMedia='img,video,[style*="background-image"],[class*="cover"],[class*="thumb"]'
    const fields='div,span,p,time,strong,small,h2,h3,h4,a,section,li,article,label'
    const dates=/^(?:(?:发布|发表)(?:于|时间)?\s*[:：]?\s*)?(?:20\d\d[./年-]\d{1,2}[./月-]\d{1,2}|昨天|今天|前天|\d+分钟前|\d+小时前)/
    const within=(node,elements)=>elements.filter(e=>node.contains(e))
    const after=(a,b)=>!!(a.compareDocumentPosition(b)&Node.DOCUMENT_POSITION_FOLLOWING)
    const clockLike=e=>dates.test(text(e))||e.matches(clockSel)&&!/^\d{1,2}:\d\d(?::\d\d)?$/.test(compact(e))
    const candidates=all(area,fields).filter(e=>(panel||after(current,e))&&!e.contains(current)&&
      !e.closest('aside,form,[role=dialog],[role=tabpanel][aria-hidden=true]')&&clockLike(e))
    const exact=candidates.filter(e=>stamp(text(e)))
    const clocks=candidates.filter(e=>!exact.some(o=>o!==e&&o.contains(e)&&!stamp(text(e)))&&
      !candidates.some(o=>o!==e&&e.contains(o)&&(exact.includes(o)||!exact.includes(e))))
    diag.dates=clocks.length
    if(!clocks.length)return pending
    let section=panel||current.parentElement
    if(!panel){
      while(section&&section!==group&&((other&&!section.contains(other))||!within(section,clocks).length))section=section.parentElement
      if(!section&&root.host)section=root
      if(!section||section===root.documentElement||section===root.body||other&&!section.contains(other))return pending
    }
    const items=new Map()
    let missing=false
    for(const clock of within(section,clocks)){
      let found=false
      for(let row=clock.parentElement;row&&row!==section&&!row.contains(current);row=row.parentElement){
        if(within(row,clocks).length!==1)break
        const before=e=>!e.contains(clock)&&after(e,clock)
        const title=all(row,titleSel).find(before)||all(row,fields).find(e=>before(e)&&
          !e.closest('button,form,[role=tab]')&&text(e)&&!/^((最近)?视频|已声明原创|置顶|已置顶|发表视频|\d+[:：]\d+)$/.test(compact(e)))
        if(!title||title.contains(clock)||!after(title,clock))continue
        const metrics=all(row,'span,div,li,b,i,button,a').filter(e=>!e.children.length&&/^[\d,.]+万?$/.test(compact(e)))
        if(!row.matches(rowSel)&&!first(row,cardMedia)){
          if(metrics.length<2||row.parentElement!==section&&within(row.parentElement,clocks).length===1&&
            (row.parentElement.matches(rowSel)||first(row.parentElement,cardMedia)))continue
        }
        items.set(row,{title,clock})
        found=true
        break
      }
      if(!found)missing=true
    }
    // A partly loaded card, including a newer one without a date, must
    // prevent auto-selecting an older video as latest.
    for(const row of items.keys()){
      for(const node of Array.from(row.parentElement.children)){
        if(!items.has(node)&&visible(node)&&!node.contains(current)&&
          (node.matches(rowSel)||node.tagName===row.tagName&&first(node,cardMedia)))missing=true
      }
    }
    diag.cards=items.size
    if(!items.size)return {pause:result('loading','recentCards')}
    return {items,missing,section}
  }
  const home=homeCards()
  if(home?.pause)return home.pause
  const possible=home?[]:all(root,rowSel).filter(e=>!e.closest('thead')&&!e.querySelector('th,[role=columnheader]'))
  const list=home?[...home.items.keys()]:possible.filter(e=>!possible.some(o=>o!==e&&o.contains(e)))
  if(!home)diag.cards=list.length
  if(!home&&!active&&tabs.length)return navigate(tabs,'published')
  if(!home&&(!managed||(!active&&!list.length))){
    for(const name of ['作品管理','视频管理','内容管理']){
      const links=navs.filter(e=>compact(e)===name&&!selected(e))
      if(links.length)return navigate(links,name==='内容管理'?'works':'videos')
    }
    if(!managed)return result('loading','management')
  }
  if(!list.length){
    if(all(root,'.empty,.empty-tip,.no-data,[data-role=empty]').some(e=>/暂无(?:视频|作品|内容|数据)|还没有(?:发表|发布)/.test(text(e))))
      return result('empty','empty')
    return result('loading','cards')
  }
  // Match an explicitly identified comment statistic. Counts can change
  // between polls and can never, by themselves, prove a complete read.
  const recentMetric=row=>{
    const numbers=new Set(),controls=new Set()
    const label=/^(?:查看)?(?:全部)?评论(?:数|量|列表|详情)?(?:[:：]?[（(]?([\d,]+)[）)]?)?$/
    const token=/(?:^|[\s_#-])comments?(?:$|[\s_-]|Count|Icon)/
    const op='button,a,[role=button],[role=link]'
    for(const e of all(row,'span,div,a,button,i,li,[role=button],[data-role=comments]')){
      const v=compact(e)
      if(!v||v.length>24||!(/^[\d,]+$/.test(v)||label.test(v)))continue
      // innerText can concatenate several neighbouring counters into one
      // run of digits, even when each counter has a separate icon.
      if(Array.from(e.children).filter(n=>visible(n)&&/\d/.test(text(n))).length>1)continue
      const names=[e.getAttribute('aria-label'),e.title].filter(Boolean).map(s=>s.replace(/\s/g,''))
      const icons=Array.from(e.querySelectorAll('svg,use,i,img,span')).filter(icon=>
        !icon.closest('[hidden]')&&style(icon).display!=='none')
      const kind=n=>['class','data-role','href','xlink:href'].some(k=>token.test(n.getAttribute(k)||''))
      const semantic=kind(e)||names.some(s=>label.test(s))||label.test(v)||
        icons.some(i=>kind(i)||['aria-label','title','alt'].some(k=>label.test(i.getAttribute(k)||'')))
      if(!semantic)continue
      const value=label.exec(v)?.[1]||v
      if(!/^(?:\d{1,9}|\d{1,3}(?:,\d{3}){1,2})$/.test(value))continue
      const el=e.closest(op)||e
      const hints=[el.getAttribute('aria-label'),el.title].filter(Boolean)
      if(hints.some(s=>!label.test(s.replace(/\s/g,''))))continue
      numbers.add(Number(value.replace(/,/g,'')))
      if(!row.contains(el)||!permitted(el)||el.closest('[form],.share,.forward,.send,.submit')||
        !/^(?:[\d,]+|(?:查看)?(?:全部)?评论(?:数|量)?[:：]?[（(]?[\d,]+[）)]?)$/.test(compact(el)))continue
      if(!el.matches(op)&&style(el).cursor!=='pointer'&&!el.matches('.comment-count,[data-role=comments]'))continue
      controls.add(el)
    }
    const buttons=[...controls].filter(e=>![...controls].some(o=>o!==e&&e.contains(o)))
    return {count:numbers.size===1?[...numbers][0]:null,button:numbers.size===1&&buttons.length===1?buttons[0]:null}
  }
  const records=[]
  let incomplete=!!home?.missing
  for(const row of list){
    const card=home?.items.get(row)
    const table=row.closest('table,[role=table],[role=grid]')
    const labels=table?all(table,'thead th,[role=columnheader]').map(compact):[]
    const cells=all(row,'td,[role=cell],[role=gridcell]')
    const column=re=>labels.length===cells.length?cells[labels.findIndex(v=>re.test(v))]:null
    const titleCell=column(/^(?:标题|(?:视频|内容|作品)(?:标题|描述|信息|名称)?)$/)
    const titleEl=card?.title||first(row,titleSel)||titleCell
    const title=text(titleEl)
    const tags=all(row,'.status,.state,.tag,.badge,.feed-status,.post-status,.video-status,.publish-status,.top-tag,.pin,[data-role=status],[data-role=pin]')
    const status=column(/^(?:(?:作品|视频|发布|发表)?状态|可见范围)$/)
    if(status)tags.push(status)
    const badges=tags.filter(e=>!titleEl?.contains(e)).map(compact)
    for(const e of all(row,'span,div,em,i,small,b')){
      if(!e.children.length&&!titleEl?.contains(e)&&!e.closest('a,button,[role=button]')&&
        /^(?:已置顶|置顶|已发表|已发布|已公开|待发布|待发表|未发布|未发表|草稿|定时发布|定时发表|审核中|待审核|仅自己可见|私密|已删除|已下架)$/.test(compact(e)))badges.push(compact(e))
    }
    if(badges.some(v=>/未发表|未发布|审核中|审核失败|未通过|待审|草稿|定时|预约|待发布|待发表|发布中|发表中|失败|私密|仅自己|仅我|不可见|好友可见|已隐藏|下架|已删除|违规|受限|已撤/.test(v)))continue
    const clock=card?.clock||column(/^(?:发表|发布)时间$/)||first(row,clockSel)
    if(!card&&!active&&!badges.some(t=>published.test(t))&&!/^(?:发布|发表)于/.test(text(clock))){incomplete=true;continue}
    const publishedAt=stamp(text(clock))
    if(!home&&publishedAt)diag.dates++
    if(!title||title.length>300||titleEl.querySelector('button,form')||titleEl.closest('button,form')){incomplete=true;continue}
    const ids=new Set(),fields=new Set()
    for(const node of [row,...all(row,'[data-object-id],[data-feed-id]')]){
      for(const field of ['objectId','feedId']){
        const id=node.dataset[field]
        if(/^[1-9]\d{0,23}$/.test(id||'')){ids.add(id);fields.add(field)}
      }
    }
    let url=''
    for(const a of all(row,'a[href]')){
      let u
      try{u=new URL(a.href,page)}catch{continue}
      if(u.origin!==origin||u.username||u.password||!/^\/web\/pages\/feed\/?$|^\/platform\//.test(u.pathname))continue
      const keys=['objectId','feedId'].filter(k=>u.searchParams.has(k))
      if(!keys.length)continue
      const id=u.searchParams.get(keys[0])
      if(keys.length!==1||u.searchParams.getAll(keys[0]).length!==1||!/^[1-9]\d{0,23}$/.test(id)){ids.add('invalid');continue}
      ids.add(id)
      fields.add(keys[0])
      if(/^\/web\/pages\/feed\/?$/.test(u.pathname))url=origin+'/web/pages/feed?'+keys[0]+'='+id
    }
    if(ids.size>1||ids.has('invalid')){incomplete=true;continue}
    const item=[...ids][0]||''
    const actions=all(row,'a[href],button,[role=button],[role=link],.comment-count,.comment-btn,.view-comment,.view-detail,[data-role=comments]')
      .filter(e=>permitted(e)&&!e.parentElement?.closest('button,a,[role=button],[role=link]'))
    const commentCol=column(/^评论(?:数|量)?$/)
    const comments=actions.filter(e=>/^(?:查看(?:全部)?评论|(?:查看)?(?:全部)?评论(?:管理|详情|列表|[（(]?\d+[）)]?))$/.test(compact(e))||
      (!card&&(commentCol?.contains(e)||e.matches('.comment-count,[data-role=comments]'))&&/^\d+$/.test(compact(e))))
    const details=actions.filter(e=>/^(?:(?:查看)?(?:作品|视频)?详情|查看(?:作品|视频))$/.test(compact(e)))
    const metric=card?recentMetric(row):null
    // Prefer a comment entry. The next choice is a work-detail link,
    // never an arbitrary number, thumbnail or generic operations button.
    const link=card&&actions.find(e=>e.matches('a[href]')&&(e.contains(titleEl)||titleEl.contains(e))&&
      /^\/platform\/(?:post|feed|work|video|content)\/detail\/?$/.test(new URL(e.href).pathname))
    const button=metric?.button||(comments.length===1?comments[0]:!comments.length&&details.length===1?details[0]:null)||link
    if(!item&&!button&&!card){incomplete=true;continue}
    const note={item,title,published:publishedAt,url,action:button?'comment':''}
    if(card){
      note.source='recent'
      if(metric.count!==null)note.commentCount=metric.count
      if(!url&&!button&&!item)note.action='wait'
    }
    if(!url&&!button&&item){
      if(fields.size!==1){incomplete=true;continue}
      note.idField=[...fields][0]
    }
    records.push({note,button,card:row,pin:badges.some(t=>/^(?:已)?置顶$/.test(t))})
  }
  if(!records.length)return result(state.open?'changed':'noCards','noPublishedCards')
  const notes=records.map(r=>r.note)
  // Raw account labels and stripped image paths stay within the extension.
  let channel='',covers=[]
  if(home&&state.identity===true){
    // A visible channel ID identifies the creator. Never infer it from a
    // nickname, a comment author or private page state.
    // This helper must remain self-contained inside each injected function.
    const readProfile=(root,blocked,insideWork)=>{
      // The ID row may be several siblings inside a profile summary. Read only
      // rendered text in compact blocks. Never accept a work title or comment.
      const owners=new Set()
      const clean=s=>s.replace(/[\u200b-\u200f\u2060\ufeff]/g,'').replace(/\s+/g,' ').trim()
      const field=/视\s*频\s*号\s*(?:I\s*D|[帐账]\s*号)/i
      const omit=blocked+',script,style,template,textarea,input,[contenteditable=true],.comment-item,.reply-item,.comment-content,.reply-content,.comment-list,.comment-panel,.comment-drawer,[data-comment-id],[data-role=comment-item],[role=dialog],.notification-list,.video-title,.work-title,.feed-title,.nickname,.nick-name,.bio,.signature'
      const valueOf=n=>{
        if(n.nodeType===3)return n.nodeValue
        if(n.nodeType!==1||!visible(n)||n.matches(omit+',svg,canvas'))return ' '
        return Array.from(n.childNodes,valueOf).join(' ')
      }
      for(const e of root.querySelectorAll('div,p,span,section,li,strong,small,header,label,aside,dt,dd,dl,h1,h2,h3,h4,b,em,a,td,article')){
        const raw=e.textContent||''
        if(raw.length>380||!field.test(clean(raw))||!visible(e)||e.closest(omit)||insideWork(e))continue
        const line=clean(valueOf(e).replace(/[\ue000-\uf8ff]/g,' '))
        const profile=!!e.closest('[class*="account"],[class*="profile"],[class*="user-info"],[class*="userInfo"],[data-role=profile]')||
          /视频\s*[:：]?\s*[\d,.]+[万亿]?\s*(?:关注者|粉丝)/.test(line)
        if(!profile&&(!/^视\s*频\s*号/.test(line)||e.closest('article')))continue
        const token=/视\s*频\s*号\s*(?:I\s*D|[帐账]\s*号)\s*[:：]?\s*([a-zA-Z0-9_-]{4,80})(?=\s*(?:$|[?？|｜·]|视频\s*[:：]?\s*\d|关注者|粉丝|复制|查看详情))/ig
        for(const m of line.matchAll(token))owners.add(m[1])
      }
      return owners
    }
    const owners=new Set()
    for(const {root} of surfaces){
      const onCard=e=>list.some(card=>card.contains(e)||e.contains(card))
      for(const id of readProfile(root,rowSel+',form,[role=tabpanel]',onCard))owners.add(id)
    }
    if(owners.size>1)return result('accountChanged','profileConflict')
    if(owners.size===1)channel=[...owners][0]
    const coverPath=block=>{
      const paths=new Set()
      for(const image of all(block,'img[src],video[poster],[style*="background-image"]')){
        const src=image.getAttribute('src')||image.getAttribute('poster')||
          image.style.backgroundImage.match(/^url\(["']?([^"')]+)["']?\)$/)?.[1]
        if(!src)continue
        try{
          const url=new URL(src,location.href)
          if(url.protocol==='https:'&&!url.username&&!url.password&&url.pathname.length>=6&&
             !/placeholder|\/default[._/-]|\/avatar[._/-]|\/icon[._/-]|\.svg$/i.test(url.pathname))
            paths.add(url.origin+url.pathname)
        }catch{}
      }
      return paths.size===1?[...paths][0]:''
    }
    if(channel){
      const paths=records.map(r=>coverPath(r.card))
      covers=paths.map(path=>path&&paths.indexOf(path)===paths.lastIndexOf(path)?path:'')
    }
  }
  const identity=state.identity===true?{channel,covers}:{}
  const match=(a,b)=>a&&a.source===b.source&&a.item===b.item&&a.title===b.title&&a.published===b.published
  if(state.open){
    if(state.identity&&state.channel!==channel)return result('changed','listChanged')
    if(!Array.isArray(state.notes)||state.notes.length!==notes.length||!notes.every((n,i)=>match(state.notes[i],n)))return result('changed','listChanged')
    const targets=records.filter(r=>match(state.open,r.note))
    if(targets.length!==1)return result('changed','ambiguous')
    const {button,note}=targets[0]
    if(state.open.action!==note.action||state.open.url!==note.url)return result('changed','listChanged')
    if(note.action==='wait')return result('opening','manual')
    if(!button||!click(button))return home?result('opening','manual'):result('noDetail','noDetail')
    return result('opening','detail')
  }
  const scope=home?.section||root
  const pages=all(scope,'.pagination,.ant-pagination,.el-pagination,.weui-desktop-pagination,[aria-label*="分页"]')
  const isFirst=pages.every(p=>{
    const v=first(p,'.active,.current,.is-active,.ant-pagination-item-active,[aria-current=page],.weui-desktop-pagination__num')
    return v&&/^(?:第)?1(?:页|\/\d+)?$/.test(compact(v))
  })
  const filters=all(scope,'input[type=search],input[placeholder*="搜索"],input[placeholder*="日期"],input[placeholder*="时间"],select,.filter-selected,.filter .selected,.filter-item.active,.filter-tag')
  const noFilter=filters.every(e=>e.closest(rowSel)||/^(?:|all|全部|全部视频|全部作品|不限|全部时间)$/.test(e.matches('select,input')?e.value.trim():compact(e)))
  const sort=all(scope,'.sort-selected,.sort-item.active,.sort-label,[aria-sort]').map(e=>compact(e)+(e.getAttribute('aria-sort')||''))
  const ordinary=records.filter(r=>!r.pin)
  const newest=notes.map(n=>n.published).sort().reverse()
  const checks={
    first:isFirst&&[page,topPage].every(u=>!u.hash&&[...u.searchParams].every(([k,v])=>/^(page|pageNo|pageNum|pageIndex)$/.test(k)&&v==='1')),
    unfiltered:noFilter,
    sort:sort.every(s=>/^(默认排序|最新(?:发布|发表)?|按?(?:发布|发表)时间(?:倒序|降序|从新到旧|↓|descending)?)$/.test(s)),
    ordered:ordinary.every((r,i)=>!i||ordinary[i-1].note.published>=r.note.published),
    unique:newest.length===1||newest[0].slice(0,Math.min(newest[0].length,newest[1].length))!==newest[1].slice(0,Math.min(newest[0].length,newest[1].length)),
    complete:!incomplete&&notes.every((n,i)=>!notes.slice(i+1).some(o=>n.item?n.item===o.item:match(n,o))),
    dated:notes.every(n=>!!n.published),
    evidence:ordinary.length>=2||sort.some(s=>/最新|降序|倒序|descending|从新到旧|↓/.test(s))||(!pages.length&&notes.length===1&&!records[0].pin)
  }
  return {status:'catalog',notes,checks,diag,...identity,canLatest:Object.values(checks).every(Boolean)}
}
// END_AMU_WXV_CATALOG

// Explicit, single-platform creator job. Only a validated local request can
// open this dashboard. No authentication state or dashboard URLs are returned.
async function collectWxv(tabId,launch,post){
  const origin='https://channels.weixin.qq.com'
  const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms))
  const send=(status,step,diag)=>post({status,step,diag})
  const tab=async id=>{try{return await chrome.tabs.get(id)}catch{return null}}
  const inject=async(id,func,...args)=>(await chrome.scripting.executeScript({target:{tabId:id},func,args}))[0]?.result
  const safe=url=>{
    const u=new URL(url)
    return u.origin===origin&&!u.username&&!u.password
  }
  const stateOf=async t=>{
    if(!t)return 'closed'
    if((await chrome.windows.get(t.windowId)).state==='minimized')return 'minimized'
    if(t.status==='loading'||t.url===launch)return 'loading'
    if(!t.url)return 'login'
    if(!safe(t.url))return 'wrongPage'
    if(/\/(?:login|captcha|verify)(?:\/|$)/i.test(new URL(t.url).pathname))return 'login'
    return ''
  }
  const start=await tab(tabId)
  if(!start||start.url!==launch)return send('other')
  await chrome.tabs.update(tabId,{url:origin+'/platform',muted:true})
  let last='',delay=450,selected,reader=tabId,before,owner,manual=false,probes=0
  let managerStamp='',fallback=false,context=null,ownerKey='',profilePolls=0
  let pendingChoice='',attempted=false,clicked=false,clickedItem='',openWait=0
  const navigation=new Set()
  while(!selected){
    await wait(delay)
    const t=await tab(tabId)
    const gate=await stateOf(t)
    const result=gate?{status:gate}:await inject(tabId,amuWxvCatalog,{identity:true,navigation:[...navigation]})
    if(result?.status!=='catalog'){
      if(result?.navigation)navigation.add(result.navigation)
      if(result?.status==='login')navigation.clear()
      last=''
      const ack=await send(result?.status||'error',result?.step,result?.diag)
      if(ack.done)return
      delay=ack.delay||650
      continue
    }
    // The profile and the work list can finish loading in either order.
    // Wait before leaving home, while the account label is still available.
    if(!result.channel&&!ownerKey&&profilePolls<4&&result.notes.some(n=>n.source==='recent'&&!n.item)){
      profilePolls++
      last=''
      const ack=await send('loading','profileWait',result.diag)
      if(ack.done)return
      delay=400+profilePolls*240
      continue
    }
    // No share tokens, tracking fields, signed URLs or page HTML on the bridge.
    const notes=result.notes.map(({item,title,published,source,commentCount})=>({item,title,published,source,commentCount}))
    ownerKey=result.channel?hex(new Uint8Array(await crypto.subtle.digest('SHA-256',
      new TextEncoder().encode('amu-wxv-owner-v1/'+result.channel)))):''
    const stamp=JSON.stringify([result.notes.map(({commentCount,...work})=>work),result.canLatest,t.url,ownerKey])
    const ack=await post({status:'catalog',notes,canLatest:result.canLatest,checks:result.checks,
      ownerKey:ownerKey||undefined,diag:ownerKey?{...result.diag,accountFound:1}:result.diag})
    if(ack.done)return
    delay=ack.delay||450
    if(!Number.isInteger(ack.noteIndex)||ack.noteIndex<0){last=stamp;continue}
    selected=result.notes[ack.noteIndex]
    if(!selected||stamp!==last||!ack.note||['title','item','published'].some(k=>selected[k]!==ack.note[k])||
       (await tab(tabId))?.url!==t.url)return send('changed')
    const titleKey=s=>s.normalize('NFC').trim().replace(/\s+/g,' ')
    if(!selected.item&&notes.filter(n=>titleKey(n.title)===titleKey(selected.title)).length!==1)return send('uncertain')
    if(ownerKey&&selected.source==='recent'&&selected.published){
      context={channel:result.channel,cover:result.covers[ack.noteIndex],
        others:notes.filter((n,i)=>i!==ack.noteIndex&&n.published&&n.title!==selected.title)
          .map(n=>[n.title,n.published]).slice(0,30)}
    }
    if(selected.action==='comment'||selected.action==='wait'){
      // Some versions open a side panel instead of a separate detail page.
      owner=t
      before=new Set((await chrome.tabs.query({windowId:t.windowId})).map(x=>x.id))
      const opened=await inject(tabId,amuWxvCatalog,{open:selected,notes,identity:true,channel:result.channel,navigation:[...navigation]})
      manual=opened?.step==='manual'
      if(opened?.status!=='opening'){
        // An interrupted click is never repeated. The user can open the
        // selected work manually after authentication in this same tab.
        if(opened?.status==='login'){
          if((await send('login')).done)return
        }else return send(['changed','accountChanged','restricted','wrongPage','uncertain'].includes(opened?.status)?opened.status:'noDetail')
      }
    }else{
      if(!/^[1-9]\d{0,23}$/.test(selected.item))return send('noDetail')
      let target=selected.url
      if(!target&&['objectId','feedId'].includes(selected.idField))target=origin+'/web/pages/feed?'+selected.idField+'='+selected.item
      if(!target||!safe(target))return send('noDetail')
      const url=new URL(target)
      if(tabLink('wxv',url)!==target||!['objectId','feedId'].some(k=>url.searchParams.get(k)===selected.item))return send('mismatch')
      await chrome.tabs.update(tabId,{url:target,muted:true})
    }
  }
  for(;;){
    await wait(550)
    if(before){
      const children=(await chrome.tabs.query({windowId:owner.windowId,url:[origin+'/*']}))
        .filter(t=>!before.has(t.id)&&t.openerTabId===tabId&&t.url&&safe(t.url))
      if(children.length>1)return send('uncertain')
      if(children.length===1){
        if((await tab(tabId))?.url!==owner.url)return send('changed')
        reader=children[0].id
        before=null
      }
    }
    const t=await tab(reader)
    let status=await stateOf(t),step='detail',diag
    if(status){managerStamp='';pendingChoice=''}
    if(!status){
      // Require the visible comment panel itself to establish its association.
      // Probe never returns comments or presses a control.
      const target={platform:'wxv',creator:true,item:selected.item,expectedTitle:selected.title,
        expectedPublished:selected.published,catalogue:context,allowLocal:!selected.item&&!clickedItem}
      const probe=await inject(reader,amuScan,{...target,probe:true},{})
      status=probe?.status||'error'
      if(probe?.step)step=probe.step
      diag=probe?.diag
      // The empty manager has no comment tab. Act only when two probes
      // agree, and only if the desktop job is still running. A stale tab,
      // a cancelled task or an inconclusive click must never trigger a retry.
      if(status==='awaitWork'&&step==='managerMatch'&&probe.candidate){
        const stamp=JSON.stringify([reader,t.url,probe.candidate])
        if(!attempted&&stamp===pendingChoice){
          const ack=await send('awaitWork','managerMatch',{...diag,selectionClicks:0})
          if(ack.done)return
          const current=await tab(reader)
          if(current?.url!==t.url||current.pendingUrl)return send('changed')
          const gate=await stateOf(current)
          pendingChoice=''
          if(gate){
            if((await send(gate)).done)return
            continue
          }
          attempted=true
          const picked=await inject(reader,amuScan,{...target,managerPick:probe.candidate,managerPage:t.url},{})
          if(picked?.status==='other')return send('changed')
          if(picked?.status!=='awaitWork'){
            if((await send(picked?.status||'error',picked?.step,picked?.diag)).done)return
            continue
          }
          clicked=picked.clicked===true
          if(clicked)clickedItem=picked.clickedItem||''
          diag=picked.diag
          step=clicked?'managerOpening':picked.step==='managerMatch'?'managerManual':picked.step
        }else if(attempted)step=clicked&&++openWait<=8?'managerOpening':'managerManual'
        else pendingChoice=stamp
      }else pendingChoice=''
      if(diag)diag.selectionClicks=+clicked
      if(status==='bound'&&clickedItem&&clickedItem!==probe.item)return send('mismatch')
      if(status==='bound'&&probe.manager){
        // Ignore mutable counts. Require stable identity across two polls
        // while a newly selected video's header and comments settle.
        const signature=JSON.stringify([reader,t.url,probe.item,probe.localMatch,ownerKey])
        if(managerStamp!==signature){
          managerStamp=signature
          if((await send('awaitWork',probe.localMatch?'managerLocal':'managerLoading',diag)).done)return
          continue
        }
      }else managerStamp=''
      if(status==='bound'){
        const item=probe.item,local=probe.localMatch===true
        if(local){
          if(item!==''||!context||!ownerKey||!probe.manager||selected.item||clickedItem)return send('mismatch')
        }else if(!/^[1-9]\d{0,23}$/.test(item)||selected.item&&selected.item!==item)return send('mismatch')
        const link=tabLink('wxv',new URL(t.url))
        if(link&&!(new URL(link).searchParams.get('objectId')===item||new URL(link).searchParams.get('feedId')===item))return send('mismatch')
        if((await tab(reader))?.url!==t.url)return send('changed')
        const ack=await post({status:'bound',item,title:selected.title,published:selected.published,link,
          ownerKey:ownerKey||undefined,localMatch:local,managerCount:probe.managerCount,diag})
        if(ack.done)return
        if(local&&!/^local-[0-9a-f]{64}$/.test(ack.readItem))return send('mismatch')
        return readWork(reader,'',origin,'wxv',local?ack.readItem:item,ack,post,true,{url:t.url,title:selected.title,
          published:selected.published,requireTitle:!selected.item,catalogue:context,local})
      }
      if(status==='other')return send('mismatch')
      if(status==='unbound'){status='awaitWork';step='unbound'}
      if(status==='loading'&&selected.source==='recent'&&(manual||++probes>=6)){
        // A home counter can be a non-interactive statistic. Use the
        // video management view once, only within this task's own tab.
        if(!fallback&&selected.published&&selected.commentCount!=null&&reader===tabId&&owner?.url===t.url&&
           /^\/platform(?:\/(?:home|index))?\/?$/.test(new URL(t.url).pathname)){
          const check=await inject(reader,amuWxvCatalog,{identity:true,navigation:[...navigation]})
          if(check?.status==='login'||check?.status==='restricted'){
            if((await send(check.status)).done)return
            continue
          }
          if(check?.status==='accountChanged'||context&&check?.status==='catalog'&&check.channel!==context.channel)return send('accountChanged')
          if(check?.status!=='catalog'||(!context&&check.channel&&!selected.item)||check.notes.filter(n=>n.title===selected.title&&n.published===selected.published&&
             n.item===selected.item&&n.source===selected.source).length!==1)return send('changed')
          if((await send('awaitWork','managerLoading',check.diag)).done)return
          const current=await tab(reader)
          if(current?.url!==t.url||current.pendingUrl||current.status==='loading')return send('changed')
          before=null
          fallback=true
          await chrome.tabs.update(reader,{url:origin+'/platform/interaction/comment?isImageMode=0',muted:true})
          continue
        }
        status='awaitWork';step='manual'
      }
    }
    const ack=await send(status,step,diag)
    if(ack.done)return
  }
}

// A creator page may use a clickable cover without exposing a note URL.
// Never read comments from such a page until the public title also matches.
function amuNoteTitle(title){
  const visible=e=>e.getClientRects().length&&getComputedStyle(e).visibility!=='hidden'
  const shown=s=>Array.from(document.querySelectorAll(s)).filter(visible)
  if(shown('.login-container,.login-mask,.login-modal,#captcha_container,iframe[src*="captcha"]').length)return 'login'
  // The recommendation rail can have many .note-title nodes on the same page.
  const detail=shown('#detail-title')
  const scope=shown('#noteContainer,.note-detail-mask,.note-detail-container').filter(n=>!n.parentElement?.closest('#noteContainer,.note-detail-mask,.note-detail-container'))
  if(scope.length>1)return 'mismatch'
  const titles=detail.length?detail:shown('.note-content .title,.note-title').filter(e=>scope.length===1&&scope[0].contains(e))
  if(!titles.length){
    if(/你访问的页面不见了|笔记不存在|暂时无法浏览|笔记已删除|笔记不可见/.test(document.title+' '+document.body?.innerText?.slice(0,200)))return 'unreadable'
    return 'loading'
  }
  const clean=s=>s.normalize('NFC').replace(/[\u200b\ufeff]/g,'').replace(/\s+/g,' ').trim()
  return titles.length===1&&(!scope.length||scope[0].contains(titles[0]))&&clean(titles[0].innerText)===clean(title)?'bound':'mismatch'
}

async function collectNotes(tabId,launch,post){
  const manager='https://creator.xiaohongshu.com/new/note-manager'
  const pause=ms=>new Promise(ok=>setTimeout(ok,ms))
  const execute=async(id,func,...args)=>(await chrome.scripting.executeScript({target:{tabId:id},func,args}))[0]?.result
  const here=async id=>{try{return await chrome.tabs.get(id)}catch{return null}}
  const quit=status=>post({status})
  let chosen,reader=tabId,delay=400,previous=null,selectPublished=true
  if((await here(tabId))?.url!==launch)return quit('other')
  await chrome.tabs.update(tabId,{url:manager,muted:true})
  while(!chosen){
    await pause(delay)
    const tab=await here(tabId)
    if(!tab)return quit('closed')
    let result
    if((await chrome.windows.get(tab.windowId)).state==='minimized')result={status:'minimized'}
    else if(tab.status==='loading'||tab.url===launch)result={status:'loading'}
    else if(!tab.url)result={status:'login'}
    else if(new URL(tab.url).origin!=='https://creator.xiaohongshu.com')return quit('wrongPage')
    else result=await execute(tabId,amuNotes,{selectPublished})
    if(result?.step==='selectTab'||result?.status==='catalog')selectPublished=false
    if(result?.status!=='catalog'){
      previous=null
      const ack=await post({status:result?.status||'error',step:result?.step})
      if(ack.done)return
      delay=ack.delay||650
      continue
    }
    const notes=result.notes.map(({item,title,published})=>({item,title,published}))
    const fingerprint=JSON.stringify([notes,result.canLatest])
    const ack=await post({status:'catalog',notes,canLatest:result.canLatest,checks:result.checks})
    if(ack.done)return
    delay=ack.delay||450
    if(!(ack.noteIndex>=0)){previous=fingerprint;continue}
    chosen=result.notes[ack.noteIndex]
    if(!chosen||previous!==fingerprint||
       (ack.note&&['item','title','published'].some(k=>ack.note[k]!==chosen[k])))return quit('changed')
    if((await here(tabId))?.url!==tab.url)return quit('other')
    if(chosen.url&&new URL(chosen.url).searchParams.get('xsec_token')||chosen.item&&!chosen.cover){
      const canonical='https://www.xiaohongshu.com/explore/'+chosen.item
      const href=new URL(chosen.url||canonical)
      if(href.origin!=='https://www.xiaohongshu.com'||tabLink('xhs',href)!==canonical)return quit('uncertain')
      const target=new URL(canonical)
      for(const field of ['xsec_token','xsec_source'])if(href.searchParams.has(field))target.searchParams.set(field,href.searchParams.get(field))
      await chrome.tabs.update(tabId,{url:target.href,muted:true})
    }else{
      // Some creator pages open a new tab with rel=noopener. Only consider
      // newly created tabs in this window, never an existing dashboard neighbour.
      const children=async()=>chrome.tabs.query({windowId:tab.windowId,url:['https://www.xiaohongshu.com/*']})
      const prior=new Set((await chrome.tabs.query({windowId:tab.windowId})).map(t=>t.id))
      const opened=await execute(tabId,amuNotes,{open:chosen,notes})
      if(opened?.status!=='opening')return post({status:opened?.status||'noCover',step:opened?.step})
      let hint=false
      try{
       for(let i=0;i<126;i++){
        await pause(i<5?400:1000)
        const current=await here(tabId)
        if(!current)return quit('closed')
        const fresh=(await children()).filter(t=>!prior.has(t.id)&&t.url&&new URL(t.url).origin==='https://www.xiaohongshu.com'&&
          (t.openerTabId===tabId||t.openerTabId==null&&t.active&&t.index===tab.index+1))
        if(fresh.length>1||fresh.length&&current.url!==tab.url)return quit('changed')
        if(fresh.length){reader=fresh[0].id;break}
        if(current.url!==tab.url)break
        if(i===4){
          const shown=await execute(tabId,amuNotes,{open:chosen,notes,hint:true})
          if(shown?.status!=='hint')return quit(shown?.status||'changed')
          hint=true
        }
        if((await post({status:hint?'waitCover':'awaitNote'})).done)return
        if(i===125)return quit('noJump')
       }
      }finally{
        if(hint&&(await here(tabId))?.url===tab.url){
          try{await execute(tabId,amuNotes,{dismiss:true})}catch{}
        }
      }
    }
  }
  for(;;){
    await pause(480)
    const tab=await here(reader)
    if(!tab)return quit('closed')
    let status='opening'
    if((await chrome.windows.get(tab.windowId)).state==='minimized')status='minimized'
    else if(!tab.url)status='login'
    else if(tab.status!=='loading'&&!tab.url.startsWith(manager)){
      const page=new URL(tab.url)
      if(page.origin!=='https://www.xiaohongshu.com')return quit('other')
      const link=tabLink('xhs',page)
      if(!link && /^\/(?:login|verify|captcha)(?:\/|$)/.test(page.pathname))status='login'
      else{
        if(!link)return quit('uncertain')
        const item=link.split('/').pop()
        if(chosen.item&&item!==chosen.item)return quit('mismatch')
        status=chosen.item&&!chosen.cover?'bound':await execute(reader,amuNoteTitle,chosen.title)
        if(status==='bound'){
          const ack=await post({status:'bound',item,title:chosen.title})
          if(ack.done)return
          return readWork(reader,'',page.origin,'xhs',item,ack,post,true)
        }
      }
    }
    if((await post({status:status==='loading'?'awaitNote':status})).done)return
  }
}

// The creator dashboard is used only to identify visibly published works.
// No client stores or API responses. Inspect presentation and navigation targets.
function amuNotes(state={}) {
  const page=new URL(location.href)
  const stop=status=>({status})
  if(page.origin!=='https://creator.xiaohongshu.com'||page.username||page.password)return stop('other')
  if(state.dismiss){
    globalThis.__amuNoteHint?.remove()
    delete globalThis.__amuNoteHint
    return stop('dismissed')
  }
  const visible=e=>{
    if(!e?.getClientRects().length||e.closest('[hidden],[aria-hidden="true"]'))return false
    const css=getComputedStyle(e)
    return css.visibility!=='hidden'&&css.display!=='none'&&css.opacity!=='0'
  }
  const all=(p,s)=>Array.from(p.querySelectorAll(s)).filter(visible)
  const find=(p,s)=>all(p,s)[0]
  const text=e=>(e?.innerText||'').replace(/\s+/g,' ').trim()
  const compact=e=>text(e).replace(/\s/g,'')
  if(/\/(?:login|verify|captcha)(?:\/|$)/.test(page.pathname)||
     find(document,'.login-container,.login-modal,.login-mask,#captcha_container,.captcha-container,.verify-mask,iframe[src*="captcha"]')||
     all(document,'[role="dialog"],.login-panel,.verify-box,.login-box').some(e=>/登录|扫码|验证|安全检查/.test(text(e))))return stop('login')
  if(!/^\/new\/note-manager\/?$/.test(page.pathname))return stop('other')
  const unsafe='button,[role="button"],input,form,textarea,[contenteditable="true"],.actions,.operation,.operations,.edit,.delete,.manage,[disabled],[aria-disabled="true"]'
  const dangerous=/编辑|修改|发布|删除|下架|设为|置顶|管理|更多操作|推广|草稿|定时|撤回/
  const ready=e=>{
    if(!visible(e)||!e.isConnected)return false
    e.scrollIntoView({block:'center',behavior:'instant'})
    const r=e.getBoundingClientRect()
    const hit=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)
    return hit&&e.contains(hit)&&!hit.closest('input,form,textarea,[disabled],[aria-disabled="true"]')
  }
  const tabs=all(document,'[role="tab"],.tab-list .tab-item,.tab-list .tab-item--active,.tabs .tab-item,.tab-list .tab')
  const active=e=>e.matches('[aria-selected="true"],.active,.is-active,.selected,.tab-item--active,.tab-active,.tab-selected')
  const released=/^已发布(?:[（(]?(\d+)[）)]?)?$/
  let publishedTabs=tabs.filter(e=>released.test(compact(e)))
  // In the creator's compact layout, the active tab is plain text. Its
  // search box is specific to the published list, including an empty search.
  const publishedSearch=find(document,'input[placeholder*="搜索已发布的笔记"],input[aria-label="搜索已发布的笔记"]')
  if(!publishedTabs.length&&publishedSearch){
    publishedTabs=all(document,'span,div,li,p,strong,button,label,a').filter(e=>released.test(compact(e))&&
      !Array.from(e.children).some(c=>released.test(compact(c)))&&
      [e.parentElement,e.parentElement?.parentElement,e.parentElement?.parentElement?.parentElement,e.parentElement?.parentElement?.parentElement?.parentElement].some(p=>
        p&&compact(p).length<180&&/审核中/.test(compact(p))&&/未通过|定时发布/.test(compact(p))))
  }
  const wait=step=>({status:'loading',step})
  if(!publishedTabs.length){
    const hint=text(document.body).slice(0,300)
    if(/扫码登录|请先登录|请完成验证|安全验证|手机号登录/.test(hint))return stop('login')
    return state.open?stop('changed'):wait(publishedSearch?'publishedTab':'publishedList')
  }
  if(publishedTabs.length!==1)return stop('uncertain')
  const tab=publishedTabs[0]
  if(!active(tab)&&(!publishedSearch||state.selectPublished)){
    if(state.open||tab.closest('a,form,[disabled],[aria-disabled="true"]')||tab.querySelector('a,input,button,[role="button"]'))return stop('uncertain')
    if(!ready(tab))return wait('publishedTab')
    tab.click()
    return wait('selectTab')
  }
  const area=tab.closest('[role="tablist"],.tab-list,.tabs')
  if(area&&tabs.some(e=>e!==tab&&!e.contains(tab)&&area.contains(e)&&active(e)))return wait('multipleTabs')
  if(find(document,'[aria-busy="true"],.loading-mask,.note-loading'))return wait('listBusy')
  const panelId=tab.getAttribute('aria-controls')
  const panel=panelId?document.getElementById(panelId):document
  if(!panel||panelId&&!visible(panel))return wait('panel')
  const candidates=all(panel,'.note-item,.note-card,.note-list-item,.note-list .item,.note-list .note,.note-list > li,.note-manager-item,[data-note-id]')
  const top=candidates.filter(e=>!candidates.some(p=>p!==e&&p.contains(e)))
  const titleSel='.note-title,.title,.note-item-title,.note-name,[data-role="note-title"]'
  const mediaSel='.cover,.note-cover,.note-image,.cover-img,.note-item-cover,[class*="cover"],[class*="Cover"],img,video,[style*="background-image"]'
  const stamp=/^(?:发布于\s*)?20\d{2}[-/.年]\d{1,2}[-/.月]\d{1,2}日?\s+\d{1,2}:\d{2}(?::\d{2})?$/
  // Derive the smallest visible row containing a single publication time,
  // a cover and a title. Do not rely on a particular framework class name.
  const timeNodes=all(panel,'span,div,p,time,em,small').filter(e=>e.childElementCount<=3&&stamp.test(text(e))&&
    !Array.from(e.children).some(c=>stamp.test(text(c)))&&!e.closest(unsafe))
  const structural=new Map()
  for(const clock of timeNodes){
    let row=clock.parentElement
    for(let depth=0;row&&row!==panel&&depth<7;depth++,row=row.parentElement){
      if(timeNodes.some(other=>other!==clock&&row.contains(other)))break
      if(!find(row,mediaSel))continue
      const titleNode=find(row,titleSel)||all(row,'div,p,span,h2,h3,h4,strong,a').find(e=>
        !e.children.length&&!e.closest(unsafe)&&!e.closest(mediaSel)&&text(e)&&
        !stamp.test(text(e))&&!/^(?:[0-9.万千亿+:]+|置顶|已置顶|已发布|审核中|未通过|仅自己可见|定时发布|草稿)$/.test(compact(e))&&
        (e.compareDocumentPosition(clock)&4))
      if(titleNode){structural.set(row,{clock,titleNode});break}
    }
  }
  const cards=top.filter(e=>![...structural.keys()].some(row=>row.contains(e)||e.contains(row)))
  cards.push(...structural.keys())
  cards.sort((a,b)=>a.compareDocumentPosition(b)&4?-1:1)
  const count=Number(compact(tab).match(released)[1])
  if(!cards.length){
    if(state.open)return stop('uncertain')
    if(count===0||all(panel,'.empty,.empty-state,.empty-container,.no-data,.empty-text').some(e=>/暂无|还没有|没有笔记|无内容/.test(text(e))))return stop('empty')
    return wait(timeNodes.length?'cardLayout':'cardDates')
  }
  const date=value=>{
    const times=[...value.matchAll(/\b(20\d\d)[-/.年](\d{1,2})[-/.月](\d{1,2})日?\s+(\d{1,2}):(\d{2})(?::(\d{2}))?(?![\d:])/g)]
    if(times.length!==1)return ''
    const [,y,m,d,h,i,s]=times[0], stamp=new Date(Date.UTC(+y,m-1,+d,+h,+i,+(s||0)))
    const out=y+'-'+m.padStart(2,'0')+'-'+d.padStart(2,'0')+' '+h.padStart(2,'0')+':'+i+(s?':'+s:'')
    return stamp.toISOString().replace('T',' ').startsWith(out)?out:''
  }
  const rows=[]
  for(const inner of cards){
    const titleNode=structural.get(inner)?.titleNode||find(inner,titleSel)
    const title=text(titleNode)
    if(!title)continue
    // In some layouts the matched node is the information column, while
    // the cover and its pin badge live in the adjacent column. Expand only
    // inside this row, never across another note or publication time.
    const heading=titleNode.getBoundingClientRect()
    let card=inner,side=[]
    if(heading.width){
      for(let region=inner,depth=0;region&&region!==panel&&depth<6;region=region.parentElement,depth++){
        if(cards.some(n=>n!==inner&&region.contains(n))||timeNodes.filter(n=>region.contains(n)).length>1)break
        const rect=region.getBoundingClientRect()
        if(rect.height>450||heading.left-rect.left<42)continue
        const media=all(region,'img,video,div,span,picture,canvas').filter(node=>{
          if(node.contains(titleNode)||node.closest(unsafe)||node.querySelector('button,input,form,textarea'))return false
          const r=node.getBoundingClientRect()
          return r.width>=38&&r.height>=48&&r.height<=Math.min(350,rect.height+3)&&r.width<=Math.min(330,rect.width*.55)&&
            r.right<=heading.left+6&&r.right>=heading.left-70&&r.left>=rect.left-3&&
            r.top<=heading.bottom+8&&r.bottom>=heading.top+18&&r.top>=rect.top-3&&r.bottom<=rect.bottom+3
        })
        if(media.length){card=region;side=media;break}
      }
    }
    const badges=all(card,'.status,.note-status,.state,.tag,.badge,.publish-status,.note-tag,.pin,.top,.top-tag,.visibility,.note-state,[class*="status"]')
      .filter(e=>!titleNode?.contains(e)&&!e.closest(unsafe)).map(compact)
    for(const e of all(card,'span,div')){
      if(!e.children.length&&!titleNode?.contains(e)&&!e.closest(unsafe)&&
        /^(?:已置顶|置顶|审核中|审核未通过|未通过|未发布|待审核|草稿|定时发布|待发布|发布中|仅自己可见|仅我可见|私密|不可见|已下架)$/.test(compact(e)))badges.push(compact(e))
    }
    if(badges.some(t=>/审核中|审核未通过|未通过|审核失败|待审核|未发布|草稿|定时|预约|待发布|发布中|发布失败|仅自己|仅我|私密|不可见|好友可见|已删除|已下架|已隐藏|违规/.test(t)))continue
    const clock=structural.get(inner)?.clock||find(card,'.publish-time,.published-at,.publish-date,.time,.note-time,.date,time,.note-date,.note-item-time')
    const published=date(text(clock)||text(card).replace(title,''))
    const pinned=/^(?:已)?置顶/.test(compact(card))&&!/^(?:已)?置顶/.test(compact(titleNode))||badges.some(b=>/^(?:已)?置顶$/.test(b))||
      (card.innerText||'').split(/\n/).some(line=>/^(?:已)?置顶$/.test(line.trim())&&line.trim()!==title)||
      all(card,'span,div,em,b,i,strong,label,p').some(e=>!titleNode?.contains(e)&&!e.closest(unsafe)&&/^(?:已)?置顶$/.test(compact(e)))
    const ids=new Set()
    for(const el of [card,...all(card,'[data-note-id]')]){
      const id=el.dataset.noteId
      if(/^[a-f0-9]{16,32}$/i.test(id||''))ids.add(id.toLowerCase())
    }
    let url=''
    for(const anchor of all(card,'a[href]')){
      let u
      try{u=new URL(anchor.href,page.href)}catch{continue}
      if(u.origin!=='https://www.xiaohongshu.com'||u.username||u.password)continue
      const id=u.pathname.match(/^\/(?:explore|discovery\/item|search_result|user\/profile\/[\w-]{1,100})\/([a-f0-9]{16,32})\/?$/i)?.[1]?.toLowerCase()
      if(!id)continue
      ids.add(id)
      const clean=new URL('/explore/'+id,u.origin)
      for(const k of ['xsec_token','xsec_source'])if(u.searchParams.get(k))clean.searchParams.set(k,u.searchParams.get(k))
      if(!url||clean.searchParams.has('xsec_token'))url=clean.href
    }
    if(ids.size>1||!title||(!ids.size&&!published))continue
    const covers=[...new Set([...side,...all(card,mediaSel)])].filter(e=>{
      if(e.closest(unsafe)||e.querySelector(unsafe)||clock&&e.contains(clock)||titleNode&&e.contains(titleNode)||e.closest('a'))return false
      const r=e.getBoundingClientRect(),c=card.getBoundingClientRect()
      if(c.width&&(!r.width||r.width<40||r.height<40||r.width>c.width*.68))return false
      if(e.matches('img,video')&&c.width&&r.left>c.left+c.width*.54)return false
      return true
    })
    const note={title,published,item:[...ids][0]||'',url}
    if(covers.length)note.cover=true
    rows.push({card,titleNode,pinned,note,covers})
  }
  if(!rows.length)return stop('noCards')
  const notes=rows.map(r=>r.note)
  if(state.open){
    const same=(a,b)=>a&&a.title===b.title&&a.published===b.published&&(a.item||'')===b.item
    if(!Array.isArray(state.notes)||state.notes.length!==notes.length||!notes.every((n,i)=>same(state.notes[i],n)))return stop('changed')
    const match=rows.filter(r=>same(state.open,r.note))
    if(match.length!==1||!state.open.published&&!state.open.item||state.open.url!==match[0].note.url)return stop('changed')
    const {card,titleNode,covers}=match[0]
    if(state.hint){
      if(!state.open.item&&rows.filter(r=>r.note.title===state.open.title).length!==1)return stop('uncertain')
      const box=document.createElement('div')
      box.setAttribute('role','status')
      box.style.cssText='position:fixed;bottom:16px;left:50%;transform:translateX(-50%);width:max-content;max-width:86vw;z-index:2147483646;pointer-events:none;background:#104e47;color:white;padding:12px 18px;border-radius:10px;box-shadow:0 6px 32px #0003;font:15px/1.7 system-ui'
      box.textContent='阿木客服已选中《'+state.open.title+'》。如未自动打开，请在两分钟内点这条笔记的封面，随后会继续获取。'
      globalThis.__amuNoteHint?.remove()
      globalThis.__amuNoteHint=box
      document.body.append(box)
      setTimeout(()=>box.remove(),125000)
      return stop('hint')
    }
    // A dashboard title can be ordinary non-interactive text. The cover
    // opens the platform-generated detail link, including its session fields.
    const targets=covers.length?[...covers].reverse():[titleNode]
    const isAction=e=>e.closest('a,button,input,select,textarea,form,[role="button"],[disabled],[aria-disabled="true"],[contenteditable="true"]')
    const risk=/edit|delete|action|operation|publish(?!ed)|setting|menu|remove|popover/i
    const safeTarget=el=>{
      if(!el||!card.contains(el)||el===card||isAction(el)||el.querySelector('a,button,input,form,textarea,select')||
         dangerous.test(text(el).replace(/^(?:已)?置顶(?=\s|\d|$)/,'')))return false
      for(let node=el;node&&node!==card;node=node.parentElement){
        if(risk.test(String(node.className))||dangerous.test((node.getAttribute('aria-label')||'')+(node.getAttribute('title')||'')))return false
      }
      return true
    }
    // Resolve the actual visible hit on the cover. Video overlays and play
    // icons can be siblings of the image rather than its descendants.
    card.scrollIntoView({block:'center',behavior:'instant'})
    const box=card.getBoundingClientRect(),heading=titleNode.getBoundingClientRect()
    const media=covers.filter(node=>{
      const r=node.getBoundingClientRect()
      return r.width>=42&&r.height>=42&&r.right<=heading.left+6&&r.left>=box.left-3&&r.top>=box.top-3&&
        r.bottom<=box.bottom+3&&r.width<=box.width*.54&&r.height<=box.height+3&&safeTarget(node)
    })
    let issue=media.length?'covered':covers.length?'notClickable':all(card,mediaSel).length?'missingMedia':'noMediaInRow'
    for(const node of media.reverse()){
      const r=node.getBoundingClientRect()
      const hit=document.elementFromPoint(r.left+r.width*.45,r.top+r.height*.46)
      if(!hit||!card.contains(hit)||!safeTarget(hit))continue
      if(hit!==node&&!node.contains(hit)&&!hit.contains(node)&&hit.parentElement!==node.parentElement)continue
      hit.click()
      return stop('opening')
    }
    for(const target of targets){
      if(!safeTarget(target)||target.closest(unsafe)||target.querySelector(unsafe))continue
      if(!covers.length&&!target.matches('[role="link"],[tabindex="0"]')&&getComputedStyle(target).cursor!=='pointer')continue
      if(ready(target)){
        target.click()
        return stop('opening')
      }
    }
    return {status:'noCover',step:issue}
  }
  const filters=all(document,'input,select,.filter-item.active,.filter-selected,.filter .selected,.filter .active,.filter-tag,.selected-filter')
  const filtered=filters.some(e=>!cards.some(c=>c.contains(e))&&
    (e.matches('input,select')?e.value.trim()&&!['all','全部'].includes(e.value)&&(!/^(checkbox|radio)$/.test(e.type)||e.checked):!/^全部(?:类型|笔记|时间)?$/.test(text(e))))
  const pagers=all(document,'.pagination,.ant-pagination,.pagination-wrapper,[class*="pagination-container"]')
  const current=all(document,'.pagination .active,.pagination .is-active,.pagination-item-active,.pagination [aria-current="page"],nav[aria-label*="分页"] [aria-current="page"],.ant-pagination-item-active,.page-current,.current-page')
  const first=current.every(e=>compact(e)==='1')&&(!pagers.length||current.length>0)&&
    [...page.searchParams].every(([k,v])=>/^(page|pageNo|pageNum|pageIndex)$/.test(k)&&v==='1')&&!page.hash
  const sorts=all(document,'.sort,.sort-item.active,.sort-selected,.sort-label,.sort-type,.order,.order-by,[aria-sort]').map(e=>compact(e)+(e.getAttribute('aria-sort')||''))
  const newest=sorts.some(s=>/最新发布|发布时间(?:倒序|降序|从新到旧|↓|descending)|按时间倒序/.test(s))
  const unknownSort=sorts.some(s=>!/^(?:按?发布时间|默认排序|最新发布|时间排序|按时间倒序)(?:倒序|降序|从新到旧|↓|descending)?$/.test(s))
  const ordinary=rows.filter(r=>!r.pinned)
  const ordered=ordinary.every((r,i)=>!i||ordinary[i-1].note.published>=r.note.published)
  const times=notes.map(n=>n.published).sort().reverse()
  const precision=times[1]?Math.min(times[0].length,times[1].length):0
  const unique=times.length===1||times[0].slice(0,precision)!==times[1].slice(0,precision)
  // Published defaults to newest first. A complete list, an explicit descending
  // control or two ordinary dated rows are needed to check that assumption.
  const evidence=count===notes.length||ordinary.length>=2||newest&&ordinary.length>0
  const checks={first,unfiltered:!filtered,sort:!unknownSort,ordered,unique,complete:rows.length===cards.length,
    covered:timeNodes.every(clock=>cards.some(card=>card.contains(clock))),dated:notes.every(n=>!!n.published),evidence}
  return {status:'catalog',notes,canLatest:Object.values(checks).every(Boolean),checks}
}
// END_AMU_NOTES

// Executed only on the dedicated Douyin task tab. No page state, network
// endpoints or other tabs are used to decide which work belongs to the owner.
function amuDiscover(route) {
  const page=new URL(location.href)
  const text=e=>(e?.innerText||'').trim()
  const visible=e=>e && e.getClientRects().length && getComputedStyle(e).visibility!=='hidden'
  const pick=(p,s)=>Array.from(p.querySelectorAll(s)).filter(visible)
  const challenge=pick(document,'[role=dialog], #captcha_container, iframe[src*="captcha"], [class*="captcha_verify"], [class*="login-mask"], .login-container, #douyin_login_comp_flat_panel, [id^="login-full-panel-"]')
  if(challenge.some(e=>/captcha|login/.test(e.id+' '+e.className)||e.tagName==='IFRAME'||/登录|验证码|安全检查|验证后|滑块|扫码/.test(text(e))))return {status:'login'}
  if(page.origin!=='https://www.douyin.com')return {status:'other'}
  const first=text(document.body).slice(0,900)
  if(/请先登录|登录后查看|登录后可|完成安全验证|请完成验证|请进行验证|安全验证中|拖动滑块/.test(first))return {status:'login'}
  if(/作品已删除|作品不存在|作品不可用|作品暂时无法|当前内容无法展示/.test(first))return {status:'unavailable'}
  if(page.pathname!==new URL(route.url).pathname||page.searchParams.has('modal_id'))return {status:'other'}
  if(route.step!=='home'){
    const stamps=pick(document,'[data-e2e="detail-video-info"] [data-e2e="detail-video-publish-time"]')
    const names=pick(document,'[data-e2e="user-info"] a').map(text).filter(Boolean)
    if(stamps.length!==1||!names.length)return {status:'loading'}
    const m=text(stamps[0]).match(/^发布时间\s*[：:]\s*(20\d{2}[-/年]\d{1,2}[-/月]\d{1,2}日?\s+\d{1,2}:\d{2})(?::\d{2})?$/)
    if(!m)return {status:'uncertain',code:'time'}
    return {status:'publication',url:page.origin+page.pathname,name:names[0],
      published:m[1].replace(/[年月/]/g,'-').replace('日','').replace(/\s+/g,' ')}
  }
  const info=pick(document,'[data-e2e="user-info"]')[0]
  const owner=text(info).match(/(?:^|\n)\s*抖音号\s*[:：]\s*([\w.-]{1,80})(?=\s|$)/)
  const name=text(info?.querySelector('h1'))
  const tabs=pick(document,'[role="tab"][aria-selected="true"]').map(t=>text(t).replace(/\s/g,''))
  const lists=pick(document,'[data-e2e="user-post-list"] ul[data-e2e="scroll-list"]')
  if(!owner||!name||!lists.length){
    if(/登录|扫码/.test(first)&&!owner)return {status:'login'}
    if(/暂无作品|还没有作品|暂时没有作品/.test(first))return {status:'uncertain',code:'empty'}
    return {status:'loading'}
  }
  if(lists.length!==1||!tabs.filter(t=>/^作品[\d.,万+]*$/.test(t)).length ||
      tabs.some(t=>/私密|合集|喜欢|收藏|推荐|最热/.test(t)))return {status:'uncertain',code:'list'}
  const container=lists[0].closest('[data-e2e="user-post-list"]').parentElement
  const search=pick(container,'input[placeholder*="作品"]')
  if(search.some(e=>e.value.trim())||!text(container).slice(0,90).includes('日期筛选')||
      /最热排序|按热度|最受欢迎|热门优先/.test(text(container).slice(0,90)))return {status:'uncertain',code:'list'}
  const candidates=[]
  let ordinary=0
  for(const card of Array.from(lists[0].children).filter(visible)){
    const links=pick(card,'a[href]').map(a=>new URL(a.href,page.href))
      .filter(u=>u.origin===page.origin&&/^\/(?:video|note)\/\d{5,24}\/?$/.test(u.pathname))
    const paths=Array.from(new Set(links.map(u=>u.origin+u.pathname.replace(/\/$/,''))))
    if(paths.length!==1)return {status:'uncertain',code:'list'}
    const pin=!!card.querySelector('[aria-label*="置顶"]')||text(card).split('\n').some(s=>s.trim()==='置顶')
    if(pin && ordinary)return {status:'uncertain',code:'list'}
    const alt=card.querySelector('img[alt]')?.alt||''
    if(!alt.startsWith(name+'：')&&!alt.startsWith(name+':'))return {status:'loading'}
    if(!candidates.some(c=>c.url===paths[0])){
      candidates.push({url:paths[0],title:(text(card.querySelector('p'))||alt.slice(name.length+1)).slice(0,140),pin})
      if(!pin)ordinary++
    }
    if(ordinary===2)break
    if(candidates.length>6)return {status:'uncertain',code:'list'}
  }
  const expected=tabs.map(t=>t.match(/^作品(\d+)$/)?.[1]).find(Boolean)
  if(!candidates.length||ordinary<2&&Number(expected)!==candidates.length)return {status:'loading'}
  return {status:'profile',owner:owner[1],name,candidates,listed:Number(expected)||0}
}

async function collectLatest(tabId,url,post) {
  if((await chrome.tabs.get(tabId)).url!==url)return
  let last='',state={route:{step:'home',url:'https://www.douyin.com/user/self'}}
  for(;;){
    const route=state.route
    if(!route||!/^https:\/\/www\.douyin\.com\/(?:user\/self|(?:video|note)\/\d{5,24})$/.test(route.url))return
    let data
    try{
      if(last!==route.url){
        const prev=await chrome.tabs.get(tabId)
        if(last&&prev.url?.split(/[?#]/)[0]!==last){await post({status:'other'});return}
        await chrome.tabs.update(tabId,{url:route.url,muted:true})
        last=route.url
      }
      await new Promise(ok=>setTimeout(ok,state.delay||480))
      const tab=await chrome.tabs.get(tabId)
      const win=await chrome.windows.get(tab.windowId)
      if(win.state==='minimized')data={status:'minimized'}
      else if(tab.status==='loading'||tab.url===url)data={status:'loading'}
      else if(!tab.url||new URL(tab.url).origin!=='https://www.douyin.com')data={status:'other'}
      else{
        const exec=async(func,args)=>(await chrome.scripting.executeScript({target:{tabId},func,args}))[0]?.result
        if(route.step==='read'){
          data=await exec(amuScan,[{platform:'dy',item:route.url.split('/').pop()},state])
        }else data=await exec(amuDiscover,[route])
      }
    }catch{
      try{await chrome.tabs.get(tabId);data={status:'retry'}}
      catch{data={status:'closed'}}
    }
    state=await post({...data,status:data?.status||'retry',reader:3})
    if(state.done)return
  }
}

chrome.runtime.onMessage.addListener((msg,sender)=>{
  if (sender.id!==chrome.runtime.id || msg.type!=='amu.start' || !sender.tab || sender.frameId!==0 ||
      !/^http:\/\/127\.0\.0\.1:\d+\/amu-v1\/[a-f0-9]{48}$/.test(sender.url)) return
  collect(sender.url,sender.tab.id).catch(()=>{})
})

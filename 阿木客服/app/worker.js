importScripts('pair.js','scan.js')
const hex = array => Array.from(new Uint8Array(array),b=>b.toString(16).padStart(2,'0')).join('')
async function sign(text) {
  const utf = new TextEncoder()
  const key = await crypto.subtle.importKey('raw',utf.encode(amuPair),{name:'HMAC',hash:'SHA-256'},false,['sign'])
  return hex(await crypto.subtle.sign('HMAC',key,utf.encode(text)))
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
  const packet = await post({nonce,latest:1,proof:await sign('hello:'+url+':'+nonce)})
  if (packet.proof!==await sign(nonce+':'+packet.info)) return
  const task=JSON.parse(packet.info)
  const spec=task.spec
  session=task.session
  if (spec.latest===true && spec.platform==='dy')return collectLatest(tabId,url,post)
  if (spec.platform==='tabs') {
    const tabs=await chrome.tabs.query({url:['https://www.douyin.com/*','https://www.xiaohongshu.com/*']})
    const works=[]
    for (const t of tabs) {
      if(!t.url)continue
      const page=new URL(t.url)
      const dy=page.hostname==='www.douyin.com'
      const item=dy?(page.searchParams.get('modal_id') || page.pathname.match(/^\/(?:video|note)\/(\d+)/)?.[1])
        :page.pathname.match(/^\/(?:explore|discovery\/item|search_result)\/([0-9a-f]{16,32})/i)?.[1]
      if(!item || !/^[0-9a-f]{5,32}$/i.test(item))continue
      const path=dy?((page.pathname.startsWith('/note/')?'/note/':'/video/')+item):('/explore/'+item)
      works.push({url:page.origin+path,title:(t.title||'').slice(0,90)})
    }
    await post({status:'tabs',works})
    const current=await chrome.tabs.get(tabId)
    if(current.url===url)await chrome.tabs.remove(tabId)
    return
  }
  const src=new URL(spec.url)
  if (!['https://www.douyin.com','https://www.xiaohongshu.com'].includes(src.origin)) return
  // Use only the tab that was opened for this task. Website credentials remain in the browser.
  const {item,platform}=spec
  let target=spec.url
  if(platform==='xhs' && !src.search) {
    const tabs=await chrome.tabs.query({url:['https://www.xiaohongshu.com/*']})
    for (const t of tabs) {
      if(!t.url)continue
      const page=new URL(t.url)
      if(!['/explore/'+item,'/discovery/item/'+item,'/search_result/'+item].includes(page.pathname))continue
      for (const k of ['xsec_token','xsec_source'])if(page.searchParams.has(k))src.searchParams.set(k,page.searchParams.get(k))
      target=src.href
      break
    }
  }
  if ((await chrome.tabs.get(tabId)).url!==url) return
  await chrome.tabs.update(tabId,{url:target,muted:true})
  let state={skip:-1}
  for (;;) {
    await new Promise(ok=>setTimeout(ok,state.delay || 450))
    let data
    try {
      const tab=await chrome.tabs.get(tabId)
      const win=await chrome.windows.get(tab.windowId)
      if(win.state==='minimized') data={status:'minimized'}
      else if(tab.status==='loading' || tab.url===url) data={status:'loading'}
      else if(!tab.url || new URL(tab.url).origin!==src.origin) data={status:'other'}
      else {
        const [reply]=await chrome.scripting.executeScript({target:{tabId},func:amuScan,args:[{item,platform},state]})
        data=reply.result || {status:'error'}
      }
    } catch {
      try { await chrome.tabs.get(tabId); data={status:'retry'} }
      catch { data={status:'closed'} }
    }
    data.reader=2
    state=await post(data)
    if(state.done) break
  }
}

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

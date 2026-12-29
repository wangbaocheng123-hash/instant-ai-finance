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
  const packet = await post({nonce,proof:await sign('hello:'+url+':'+nonce)})
  if (packet.proof!==await sign(nonce+':'+packet.info)) return
  const task=JSON.parse(packet.info)
  const spec=task.spec
  session=task.session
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
chrome.runtime.onMessage.addListener((msg,sender)=>{
  if (sender.id!==chrome.runtime.id || msg.type!=='amu.start' || !sender.tab || sender.frameId!==0 ||
      !/^http:\/\/127\.0\.0\.1:\d+\/amu-v1\/[a-f0-9]{48}$/.test(sender.url)) return
  collect(sender.url,sender.tab.id).catch(()=>{})
})

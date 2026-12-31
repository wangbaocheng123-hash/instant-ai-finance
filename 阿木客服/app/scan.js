// Shared by the desktop browser and the optional Chrome/Edge extension.
// Only interact with rendered comment controls on the selected work.
function amuScan(job, state) {
  const dy = job.platform === 'dy'
  const here = new URL(location.href)
  const id = dy ? (here.searchParams.get('modal_id') || here.pathname.match(/^\/(?:video|note)\/(\d+)/)?.[1])
                : here.pathname.match(/^\/(?:explore|discovery\/item|search_result)\/([a-f0-9]+)/i)?.[1]
  if (here.origin !== (dy ? 'https://www.douyin.com' : 'https://www.xiaohongshu.com') || id !== job.item)
    return {status:'other'}
  const all = (p,s) => Array.from(p.querySelectorAll(s))
  const shown = el => el && el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden'
  const txt = el => (el?.innerText || '').trim()
  const find = (p,s) => all(p,s).find(shown)
  const active = dy ? find(document,'[data-e2e="feed-active-video"]') : find(document,'.note-detail-mask, #noteContainer')
  const playing = active?.className?.toString().match(/\bvideo_(\d+)\b/)
  if (dy && playing && playing[1] !== id) return {status:'other'}
  const rootSel = dy ? '[data-e2e="comment-list"]' : '.comments-container, .comments-el'
  const root = (active && find(active,rootSel)) || find(document,rootSel)
  const dialogs = all(document,'[role="dialog"], [class*="login-mask"], .login-container, #captcha_container, [class*="captcha_verify"], iframe[src*="captcha"]').filter(shown)
  if (dialogs.some(e=>/验证|验证码|扫码登录|登录后|快速登录|安全检查/.test(txt(e)) || /captcha/.test(e.id) || e.tagName==='IFRAME'))
    return {status:'login'}
  let verified={}
  if(state.route){
    const route=state.route
    if(!dy || route.step!=='read' || here.origin+here.pathname!==route.url || here.searchParams.has('modal_id'))return {status:'other'}
    if(find(document,'#douyin_login_comp_flat_panel, [id^="login-full-panel-"]'))return {status:'login'}
    const stamps=all(document,'[data-e2e="detail-video-info"] [data-e2e="detail-video-publish-time"]').filter(shown)
    const author=all(document,'[data-e2e="user-info"] a').filter(shown).map(txt).find(Boolean)
    if(!stamps.length||!author)return {status:'loading'}
    const date=txt(stamps[0]).match(/^发布时间\s*[：:]\s*(20\d{2})[-/年](\d{1,2})[-/月](\d{1,2})日?\s+(\d{1,2}):(\d{2})(?::\d{2})?$/)
    if(!date||stamps.length!==1)return {status:'uncertain',code:'time'}
    const parts=date.slice(1).map(s=>s.padStart(2,'0'))
    const published=parts.slice(0,3).join('-')+' '+parts.slice(3).join(':')
    if(published!==route.published || author!==route.name)return {status:'other'}
    verified={url:route.url,published,ownerName:author}
  }
  const icon = dy && ((active && find(active,'[data-e2e="feed-comment-icon"]')) || find(document,'[data-e2e="feed-comment-icon"]'))
  if (!root) {
    if (icon && !state.opened) { icon.click(); return {status:'opening'} }
    const t = document.body?.innerText || ''
    return {status:/验证后继续|请完成验证|安全验证|登录后查看|扫码登录|请先登录/.test(t) ? 'login' :
      /作品已删除|作品不存在|笔记不存在|笔记暂时无法浏览|当前内容无法展示/.test(t) ? 'unavailable' : 'loading'}
  }
  const around = root.parentElement
  const header = dy ? txt(around.querySelector('.comment-header-inner-container')) || txt(around).slice(0,45)
                    : txt(root.querySelector('.total, .comments-title')) || txt(root).slice(0,45)
  const m = header.replace(/[,，]/g,'').match(/(?:全部评论|评论|共)\s*[(（]?\s*(\d+)(?![\d.万千+])/)
  const alt = (icon || (dy && document.querySelector('[data-e2e="feed-comment-icon"]')))?.textContent?.trim().replace(/,/g,'')
  const total = m ? Number(m[1]) : /^\d+$/.test(alt || '') ? Number(alt) : null
  const sel = dy ? '[data-e2e="comment-item"]' : '.comment-item'
  const nodes = all(root,sel).filter(shown)
  const keys = new Map(), rows = [], counts = new Map()
  const knownIds = new Set(state.known || [])
  let invalid = 0
  function content(el) {
    if (!el) return ''
    const copy = el.cloneNode(true)
    copy.querySelectorAll('button,script,style,[hidden],[aria-hidden="true"],.expand,.show-more').forEach(x=>x.remove())
    copy.querySelectorAll('img').forEach(x=>x.replaceWith(x.alt || '[图片]'))
    copy.querySelectorAll('br').forEach(x=>x.replaceWith('\n'))
    return copy.textContent.trim().replace(/\u200b/g,'').slice(0,12001)
  }
  function at(el,s) { return all(el,s).find(x=>x.closest(sel)===el) }
  for (const el of nodes) {
    const info = at(el,dy ? '.comment-item-info-wrap' : '.author-wrapper, .author')
    const author = info?.querySelector(dy ? 'a[href*="/user/"]' : 'a[href*="/user/profile/"], .name')
    const uid = author?.getAttribute('href')?.split('/user/').pop()?.replace(/^profile\//,'').split(/[/?#]/)[0] || ''
    const nativeId = (el.getAttribute('data-comment-id') || el.getAttribute('data-cid') ||
      (dy && info.querySelector('[data-e2e="video-comment-more"] [id^="tooltip_"]')?.id.match(/^tooltip_(\d{15,24})$/)?.[1]) ||
      el.id.match(/^comment[-_](\w+)$/)?.[1] || '').slice(0,160)
    let parentNode = el.parentElement.closest(sel)
    if (!dy && !parentNode && el.closest('.reply-container, .sub-comments')) {
      parentNode = el.closest('.parent-comment')?.querySelector(sel)
      if (!parentNode || parentNode===el) {invalid++;continue}
    }
    if (parentNode && !keys.has(parentNode)) {invalid++;continue}
    const parent = keys.get(parentNode) || ''
    // Keep the thread anchor for newly added children. On a recognised ID
    // do not extract or transmit its comment body, timestamp or like count.
    if(nativeId && knownIds.has(nativeId)){
      const key='id:'+nativeId
      keys.set(el,key)
      rows.push({key,parent,uid,known:true})
      continue
    }
    const name = (txt(author) || content(author)).replace(/\s+作者$/,'') || (author?.getAttribute('href')?'昵称未显示':'')
    const cell = dy ? info?.nextElementSibling : at(el,'.content')
    const stats = at(el,dy ? '.comment-item-stats-container' : '.interactions, .info')
    if (!name || !cell || cell.contains(stats) || cell.matches('button,[role="button"]') ||
        (dy && (!stats || !cell.nextElementSibling || cell.nextElementSibling.contains(stats)))) {invalid++;continue}
    const body = content(cell)
    if (!body || body.length>12000) {invalid++;continue}
    // Relative timestamps and likes change between two runs. Keep only the
    // identity, content and occurrence within this thread in the fallback key.
    const base = JSON.stringify([parent,uid||name,body])
    const occurrence = (counts.get(base)||0)+1
    counts.set(base,occurrence)
    const key = nativeId ? 'id:'+nativeId : 'row:'+base+':'+occurrence
    keys.set(el,key)
    const date = dy ? cell.nextElementSibling : at(el,'.date')
    const likes = txt(stats?.querySelector(dy?'p span':'.like-wrapper .count, .like .count'))
    const mine = all(info,'span, .tag, div').some(e=>e!==author && !e.children.length && txt(e)==='作者' && !e.closest('.meTuPoyz')) || /\s+作者$/.test(txt(author))
    rows.push({key,parent,name,uid,body,published:txt(date).split(/[·\n]/)[0],mine,likes:/^\d+$/.test(likes)?Number(likes):0})
  }
  const tail = txt(root).slice(-120)
  const ended = /(?:^|\n)(?:暂时没有更多|没有更多|到底了|暂时没有评论|暂无评论|还没有评论|[-—]\s*THE END\s*[-—])[^\n]{0,10}$/i.test(tail)
  const title = document.title.replace(/\s*[-_]\s*(抖音|小红书).*$/,'').slice(0,140)
  const selector = dy ? 'button.comment-reply-expand-btn, .replyContainer button, .replyContainer [role="button"]' :
    '.show-more, .more-replies, .reply-container .expand, .list-container .more'
  const label = e => txt(e).replace(/\s/g,'')
  const expand = e => shown(e) && !e.closest('.content,.comment-item-info-wrap') &&
    /^(?:展开|查看|加载|还有|更多).{0,16}(?:回复|条|更多)$/.test(label(e))
  // A thread can change from "展开…条回复" to "展开更多" several times.
  // Keep the stable parent key across button replacements and late arrivals.
  const groups = [], buttons = [], known = new Set()
  for(const button of all(root,selector).filter(expand)){
    const parent = button.closest(sel) || (!dy && button.closest('.parent-comment')?.querySelector(sel))
    const key = keys.get(parent)
    if(!key){invalid++;continue}
    if(known.has(key))continue
    known.add(key)
    groups.push(key)
    buttons.push(button)
  }
  const clash=state.route && m && /^\d+$/.test(alt||'') && Number(alt)!==total
  const result = {status:'reading',rows,total:clash?null:total,invalid,title,more:groups.length,groups,ended,
                  empty:nodes.length===0 && /暂时没有评论|暂无评论|还没有评论/.test(tail),...verified}
  if (find(document,'#douyin_login_comp_flat_panel, [id^="login-full-panel-"]') ||
      /登录后可?查看更多评论|登录查看更多评论|登录后查看评论/.test(txt(around).slice(-120))) {
    result.status='login'; return result
  }
  // The desktop WebView also understands the numeric part of this protocol.
  // -1 loads main comments, -2 observes only, -3 revisits the top of the list.
  const index = state.skip ?? -1
  if (index === -2) return result
  if (index === -3) {
    root.scrollIntoView({block:'start',behavior:'instant'})
    return result
  }
  if (index >= 0) {
    const i = state.target ? groups.indexOf(state.target) : index
    const button = buttons[i]
    if (!button || !button.isConnected || !expand(button)) return result
    // The outer strip spans the whole row. The clickable label can be a
    // descendant with its own handler. Never target a "回复" or "收起" action.
    const inner = all(button,'span,div').filter(e=>shown(e) && label(e)===label(button))
    const text = inner.at(-1) || button
    text.scrollIntoView({block:'center',behavior:'instant'})
    if (state.cooldown) return result
    result.attempt = groups[i]
    if (button.disabled || button.getAttribute('aria-disabled')==='true') return result
    const rect = text.getBoundingClientRect()
    const hit = document.elementFromPoint(rect.left+rect.width/2,rect.top+rect.height/2)
    if(!hit || !button.contains(hit) || !button.isConnected || !expand(button))return result
    const target = state.variant===1 ? (inner[0]||text) : state.variant===2 ? hit : text
    if (target.closest('button,[role=button]') && dy && target.closest('button,[role=button]')!==button) return result
    target.click()
    result.clicked = groups[i]
    return result
  }
  if (!ended) {
    let scroller = root
    while(scroller && !(scroller.scrollHeight>scroller.clientHeight+3 &&
           /auto|scroll|overlay/.test(getComputedStyle(scroller).overflowY))) scroller=scroller.parentElement
    scroller ||= document.scrollingElement
    const before = scroller.scrollTop
    if (nodes.length) nodes.at(-1).scrollIntoView({block:'center',behavior:'instant'})
    else root.scrollIntoView({block:'start',behavior:'instant'})
    if (scroller.scrollTop<=before+1 && scroller.scrollHeight>scroller.clientHeight)
      scroller.scrollTop = before + Math.floor(scroller.clientHeight*.82)
    result.moved = scroller.scrollTop>before+1
  }
  return result
}

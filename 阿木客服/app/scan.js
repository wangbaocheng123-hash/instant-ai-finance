// Shared by the desktop browser and the optional Chrome/Edge extension.
// Only interact with rendered comment controls on the selected work.
function amuScan(job, state) {
  // All adapters use the same stable keys. Time and like counts are mutable.
  const knownIds=new Set(state.known||[]), occurrences=new Map()
  function rowKey(id,parent,author,body){
    const token=JSON.stringify([parent,author,body])
    const n=(occurrences.get(token)||0)+1
    occurrences.set(token,n)
    return id?'id:'+id:'row:'+token+':'+n
  }
  function visibleContent(el,exclude){
    function read(node){
      if(node.nodeType===3)return node.nodeValue
      if(node.nodeType!==1||node.matches('button,[role=button],style,script,svg,[hidden],[aria-hidden=true],.show-more,.expand,'+exclude))return ''
      const css=getComputedStyle(node)
      if(css.display==='none'||css.visibility==='hidden')return ''
      if(node.tagName==='IMG')return node.alt||'[图片]'
      if(node.tagName==='BR')return '\n'
      return Array.from(node.childNodes,read).join('')
    }
    return read(el).trim().replace(/\u200b/g,'').slice(0,12001)
  }
  // Chrome serializes only amuScan. Keep site readers inside this function.
  if(job.platform==='bili')return amuBili(job,state)
  if(job.platform==='wxv')return amuWxv(job,state)
  if(!['dy','xhs'].includes(job.platform))return {status:'other'}
  function amuBili(job,state) {
    const url=new URL(location.href)
    const id=url.pathname.match(/^\/video\/(BV[A-Za-z0-9]{10}|av\d{1,24})\/?$/)?.[1]
    if(url.origin!=='https://www.bilibili.com'||!id||id!==job.item)return {status:'other'}
    const text=e=>(e?.innerText||'').trim()
    const view=e=>e?.shadowRoot||e
    const shown=e=>e&&!e.closest('[hidden],[aria-hidden=true]')&&getComputedStyle(e).visibility!=='hidden'&&
      (e.getClientRects().length||e.shadowRoot?.querySelector(':not(style)')?.getClientRects().length)
    const all=(root,sel)=>Array.from(root?.querySelectorAll(sel)||[]).filter(shown)
    const find=(root,sel)=>all(root,sel)[0]
    if(find(document,'.bili-mini-mask,.bili-mini-login,.geetest_panel,.geetest_panel_box,iframe[src*="captcha"]')||
       all(document,'[role="dialog"],.bili-dialog,.login-tip').some(e=>/登录|验证|扫码/.test(text(e))))return {status:'login'}
    if(find(document,'.error-container,.error-wrap')&&/稿件不存在|视频不存在|视频已失效|视频不见了/.test(text(document.body)))return {status:'unavailable'}
    const hosts=all(document,'bili-comments')
    if(hosts.length>1)return {status:'other'}
    const modern=hosts.length>0
    const host=hosts[0]||find(document,'#comment .reply-warp,#comment .comment-list,#comment .reply-list,.bb-comment,.reply-warp')
    if(!host){
      find(document,'#comment,#commentapp')?.scrollIntoView({block:'start'})
      return {status:'loading'}
    }
    const root=view(host)
    if(all(root,'#login-tip,.login-tip,.login-mask,.empty').some(e=>/登录|验证/.test(text(e))))return {status:'login'}
    const header=view(find(root,'bili-comments-header-renderer'))||(modern?root:host.closest('#comment,.reply-warp,.bb-comment')||root)
    const title=text(find(document,'h1.video-title,h1'))||document.title.replace(/[_-]哔哩哔哩.*$/,'')
    const count=text(find(header,'#count,.total-reply,.results,.comment-count,#title .count')||find(header,'#title')).replace(/[,，\s]/g,'')
    const num=count.match(/^(?:评论(?:区)?|共)?[(（]?(\d+)[）)]?(?:条评论|条|评论)?$/)
    const total=num?Number(num[1]):null
    // Compare visible profile links on this video with the sender's own
    // profile. Mentions, reply targets, nicknames and recommendations cannot
    // establish authorship. A collaboration may have several uploaders.
    const userId=value=>/^[1-9]\d{0,23}$/.test(value||'')?value:''
    function spaceId(a){
      const raw=a?.getAttribute('href')
      if(!raw)return ''
      let u
      try{u=new URL(raw,url)}catch{return ''}
      if(u.origin!=='https://space.bilibili.com'||u.username||u.password)return ''
      return userId(u.pathname.match(/^\/(\d+)\/?$/)?.[1])
    }
    const content='bili-rich-text,#content,.content,.text,.reply-content,.reply-text,.reply-box-text,.reply-to,.reply-target'
    const owners=new Set()
    for(const a of all(document,'#v_upinfo a[href],.up-info-container a[href],.up-info a.up-name[href],#up-info a.up-name[href],.video-owner a[href]')){
      if(a.closest('#comment,#commentapp,.bb-comment,.reply-warp,.reply-item,.sub-reply-item,bili-comments,.recommend-list,.video-card,.rec-list,.video-card-reco,.user-card'))continue
      if(!a.matches('.up-name,.up-face,.up-avatar,.user-name,[data-role=owner],.up-name a,.up-face a,.up-avatar a,.up-info--left a,.video-owner a'))continue
      const mid=spaceId(a)
      if(mid)owners.add(mid)
    }
    const owner=owners.size===1?[...owners][0]:''
    const sender=(part,user,el)=>{
      const belongs=e=>{
        const thread=e.closest('.sub-reply-item,.reply-item.reply-wrap')
        return !e.closest(content)&&(!thread||thread===el)
      }
      const who=all(user,'#user-name,.user-name,.sub-user-name,.user a.name').find(belongs)||
        all(user,'a[href*="space.bilibili.com/"]').find(belongs)
      const link=who?.closest('a[href]')||who?.querySelector('a[href]')
      const ids=new Set([spaceId(link),...['data-user-profile-id','data-user-id','data-mid'].map(k=>userId(who?.getAttribute(k)))].filter(Boolean))
      const uid=ids.size===1?[...ids][0]:''
      const verified=!!owner&&uid===owner
      const badge=all(user,'#up,#up-icon,.up-icon,.up-identify,.is-up,[title="UP主"],[aria-label="UP主"]').some(e=>
        belongs(e)&&!e.matches('a,#user-name,.user-name,.sub-user-name'))
      // An explicit mismatch takes precedence over a badge. Avoid using
      // labels from the body or the badge of a child reply as evidence.
      const mine=verified||ids.size<=1&&owners.size<=1&&(!uid||!owner)&&badge
      return {who,uid,verified,mine}
    }
    // Restrict expansion to read-only navigation even across component roots.
    function safeExpand(button){
      for(let e=button;e;e=e.parentElement||e.getRootNode()?.host){
        if(e.matches('form,[form],input,textarea,[contenteditable=true],[disabled],[aria-disabled=true],.disabled,button[type=submit],button[type=reset],a[href]:not([href="#"]),.content,.reply-content,bili-rich-text'))return false
        if(/发送|发表|提交|发布|删除|点赞|转发|分享|举报|回复评论|写回复/.test([e.getAttribute('aria-label'),e.title].join(' ')))return false
        if(e===host)break
      }
      return true
    }
    const rows=[],groups=[],buttons=[]
    let invalid=0
    function read(el,parent,thread){
      const part=view(el),user=view(find(part,'bili-comment-user-info'))||part
      const {who:author,uid,verified,mine}=sender(part,user,el)
      const native=[el,thread].filter(Boolean).map(e=>e.dataset.rpid||e.dataset.replyId||e.dataset.id||e.id.match(/^(?:reply|comment)[-_]?(\d+)$/)?.[1]).find(v=>/^\d{1,30}$/.test(v))
      if(native&&knownIds.has(native)&&!mine){
        const key='id:'+native
        rows.push({key,parent,uid,known:true})
        return key
      }
      const name=text(author)
      const rich=find(part,'bili-rich-text')
      const cell=rich?find(view(rich),'#contents,#content')||rich:find(part,'.reply-content,.text,#content')
      if(!name||!cell||cell.contains(author)){invalid++;return ''}
      const body=visibleContent(cell,'.more,.reply-btn')
      if(!body||body.length>12000){invalid++;return ''}
      const key=rowKey(native,parent,uid||name,body)
      const actions=view(find(part,'bili-comment-action-buttons-renderer'))||part
      const published=text(find(actions,'#pubdate,.reply-time,.sub-reply-time,.time'))
      const likes=text(find(actions,'#like #count,.reply-like .like-num,.like-num,.like span')).replace(/,/g,'')
      rows.push({key,parent,name,uid,body,published,mine,...(verified?{ownerVerified:true}:{}),likes:/^\d+$/.test(likes)?Number(likes):0})
      return key
    }
    const threads=all(root,modern?'bili-comment-thread-renderer':'.reply-item,.list-item.reply-wrap')
      .filter(e=>!e.parentElement?.closest('.sub-reply-container,.reply-box,.reply-item,.list-item.reply-wrap'))
    for(const thread of threads){
      const t=view(thread)
      const main=find(t,modern?'bili-comment-renderer':'.root-reply-container,.root-reply,.con')
      if(!main){invalid++;continue}
      const key=read(main,'',thread)
      if(!key)continue
      const replies=view(find(t,'bili-comment-replies-renderer,.sub-reply-container,.reply-box'))||t
      for(const reply of all(replies,'bili-comment-reply-renderer,.sub-reply-item,.reply-item.reply-wrap'))read(reply,key)
      const options=all(replies,'#view-more bili-text-button,#more bili-text-button,#pagination bili-text-button,.view-more .jump,.view-more .btn-more,.pagination .next,.reply-page .next')
      for(const trigger of [...options,...all(replies,'#view-more,#more,.view-more')]){
        const button=find(view(trigger),'button')||trigger
        const label=text(button).replace(/\s/g,'').replace('，',',')
        if(!/^(?:(?:共|还有)\d+条回复,?)?(?:点击查看|查看全部|查看全部回复|查看\d+条回复|展开(?:更多|\d+条)?回复|更多回复|下一页)$/.test(label))continue
        if(!safeExpand(button))continue
        groups.push(key);buttons.push(button);break
      }
    }
    const tail=text(find(root,'#end,.no-more,.reply-end,.end,.empty,.empty-state,#empty'))
    const empty=!threads.length&&/暂无评论|还没有评论|还没有人评论|快来发表/.test(tail)
    const ended=empty||/没有更多|到底了|没有更多评论|到达底部/.test(tail)
    const out={status:'reading',rows,invalid,total,title:title.slice(0,140),groups,more:groups.length,ended,empty}
    const skip=state.skip??-1
    if(skip===-3)host.scrollIntoView({block:'start',behavior:'instant'})
    if(skip===-1&&!ended)(threads.at(-1)||host).scrollIntoView({block:'end',behavior:'instant'})
    if(skip>=0){
      const i=state.target?groups.indexOf(state.target):skip
      const button=buttons[i]
      if(!button?.isConnected)return out
      button.scrollIntoView({block:'center',behavior:'instant'})
      if(state.cooldown)return out
      out.attempt=groups[i]
      const r=button.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2
      let hit=document.elementFromPoint(x,y)
      for(let depth=0;hit?.shadowRoot?.elementFromPoint&&depth<8;depth++){
        const inner=hit.shadowRoot.elementFromPoint(x,y)
        if(!inner||inner===hit)break
        hit=inner
      }
      if(button.contains(hit)&&shown(button)&&safeExpand(hit)){button.click();out.clicked=groups[i]}
    }
    return out
  }

  // A player, a comment count alone or an unrecognised list cannot confirm zero.
  function amuWxv(job,state){
    const u=new URL(location.href)
    const creator=job.creator===true, probe=creator&&job.probe===true
    const picking=creator&&!probe&&typeof job.managerPick==='string'
    const feed=path=>/^\/web\/pages\/feed\/?$/.test(path)
    const home=path=>/^\/platform\/(?:home|index)\/?$/.test(path)
    const platform=path=>home(path)||/^\/platform(?:\/(?:post|content|video|feed|work|comment|manage)(?:\/(?:detail|comments?|list|manage|published|post|video|index|\d+)){0,2})?\/?$/.test(path)
    const management=url=>creator&&/^\/platform\/interaction\/comment\/?$/.test(url.pathname)
    const idsOf=url=>['objectId','feedId'].flatMap(k=>url.searchParams.getAll(k))
    const valid=id=>typeof id==='string'&&/^\d{1,24}$/.test(id)
    const check=url=>{
      if(url.origin!=='https://channels.weixin.qq.com'||url.username||url.password)return 'other'
      if(/\/(?:login|captcha|verify)(?:\/|$)/i.test(url.pathname))return 'login'
      if(management(url)){
        if(url.hash||![...url.searchParams].every(([k])=>k==='isImageMode')||
           url.searchParams.getAll('isImageMode').length>1)return 'managerUnsupported'
        if(url.searchParams.has('isImageMode')&&url.searchParams.get('isImageMode')!=='0')
          return url.searchParams.get('isImageMode')==='1'?'managerMode':'managerUnsupported'
        return
      }
      const ids=idsOf(url)
      if(!(feed(url.pathname)||creator&&platform(url.pathname))||url.hash||home(url.pathname)&&url.search||
         Array.from(url.searchParams.keys()).some(k=>/^action$/i.test(k))||
         (feed(url.pathname)&&ids.length!==1)||ids.length>1||
         ids.some(id=>!valid(id)||job.item&&id!==job.item))return 'other'
    }
    const localRead=management(u)&&job.localRead===true&&job.item===''
    if(job.platform!=='wxv'||!valid(job.item)&&!localRead&&!((probe||picking)&&(job.item==null||job.item==='')))return {status:'other'}
    if(picking&&(!management(u)||job.managerPage!==u.href))return {status:'other'}
    const gate=check(u)
    if(gate==='managerMode')return probe||picking?{status:'awaitWork',step:'managerMode'}:{status:'other'}
    if(gate)return {status:gate}
    let styles=new WeakMap()
    const rendered=e=>{
      if(!e)return true
      if(!styles.has(e)){
        const css=e.ownerDocument.defaultView.getComputedStyle(e)
        styles.set(e,css.visibility!=='hidden'&&css.display!=='none'&&css.opacity!=='0'&&
          css.contentVisibility!=='hidden'&&rendered(e.parentElement))
      }
      return styles.get(e)
    }
    const visible=e=>e.isConnected&&e.getClientRects().length&&!e.closest('[hidden],[aria-hidden=true],[inert]')&&rendered(e)
    const all=(node,s)=>Array.from(node.querySelectorAll(s)).filter(visible)
    const text=e=>(e?.innerText||'').trim()
    const row='.comment-item,.comment_item,.commentItem,.comment-list-item,.reply-item,.reply_item,.sub-comment-item,li[data-comment-id],[data-role=comment-item]'
    const thread='.comment-thread,.parent-comment,.comment-group', children='.reply-list,.reply-container,.sub-comments,.sub-comment-list'
    const isGate=e=>/登录|扫码|验证|安全检查|滑块/.test(text(e))
    const restricted=s=>/访问受限|访问异常|操作频繁|访问频繁|操作过于频繁|请求频繁|无权(?:限)?(?:访问|查看)|没有权限|暂无权限|权限不足|无权限|限制访问|[账帐][号户](?:存在风险|异常|受限|被封)|安全风险|风险提示|功能受限|当前不可访问|暂时无法访问/.test(s)
    const list='.comment-list,.comment_list,.commentList,.feed-comment-list,[data-role=comment-list],[aria-label="评论列表"]'
    // Some dashboard cards wrap their speech-bubble number in a
    // comment-container. It is neither a second drawer nor an empty list.
    const counter=e=>creator&&/^\/platform(?:\/(?:home|index))?\/?$/.test(e.ownerDocument.location.pathname)&&e.matches('.comment-container')&&
      /^[\d,]+$/.test(text(e))&&!e.querySelector(row+','+list+',.comment-panel,[data-role=comment-panel]')&&
      !e.closest('.comment-drawer,.comment-dialog,[role=dialog]')
    // Rebuild the visible trees each pass. Never request access to another
    // origin, inspect a closed root, or use the outer page to bind an iframe.
    const trees=[{node:document,hosts:[],page:u,outer:[]}], panels=[]
    for(const tree of trees){
      const {node,hosts,page,outer}=tree
      const notices=all(node,'[role=dialog],[role=alert],.login-tip,.login-tips,.login-panel,.comment-login,.weui-dialog,.risk-tip,.error-page,.verify-dialog,.access-denied,.security-tip,.comment-tips,.error-tip')
        .filter(e=>!e.closest(row)&&!e.querySelector(row))
      if(notices.some(e=>restricted(text(e))))return {status:'restricted'}
      if(all(node,'.login-mask,.login-container,.login-dialog,.login-qrcode,.scan-login,#captcha_container,iframe[src*="captcha"],.verify-mask').length||
         notices.some(isGate))return {status:'login'}
      const roots=all(node,list+',.comment-panel,.comment-container,[data-role=comment-panel]').filter(e=>!e.closest(row)&&!counter(e))
      for(const root of roots)if(!roots.some(x=>x!==root&&x.contains(root)))panels.push({root,roots,tree})
      if(!roots.length&&!node.querySelector(row)){
        const msg=(node.host?Array.from(node.children).filter(visible).map(text).join(' '):text(node.body)).slice(0,450)
        if(restricted(msg))return {status:'restricted'}
        if(/请先登录|扫码登录|登录后(可)?查看|请完成验证|安全验证|滑块验证/.test(msg))return {status:'login'}
        if(/作品不存在|视频已删除|内容不可见|该内容已被删除/.test(msg))return {status:'unavailable'}
      }
      if(!creator)continue
      for(const host of node.querySelectorAll('*')){
        if(!(host.shadowRoot||host.tagName==='IFRAME')||!visible(host)||host.closest(row))continue
        if(host.shadowRoot){
          trees.push({...tree,node:host.shadowRoot,hosts:[...hosts,host]})
          continue
        }
        if(!host.getAttribute('src')||host.hasAttribute('srcdoc')||host.hasAttribute('sandbox'))continue
        let src
        try{src=new URL(host.src)}catch{continue}
        if(src.origin!==u.origin)continue
        const blocked=check(src)
        if(blocked)return {status:blocked}
        let child
        try{child=host.contentDocument}catch{return {status:'restricted'}}
        if(!child||child.URL==='about:blank')return {status:'loading'}
        const actual=new URL(child.URL), status=check(actual)
        if(status)return {status}
        trees.push({node:child,hosts:[...hosts,host],page:actual,outer:[...outer,...idsOf(page),...idsOf(src)]})
      }
    }
    // Input is the verified single-video comment pane, never the video list.
    function managementRows(root,tab){
      // Exclude the work summary above the active comment tab.
      const within=(el,sel)=>all(el,sel).filter(n=>n===tab||tab.compareDocumentPosition(n)&Node.DOCUMENT_POSITION_FOLLOWING)
      const pending={status:'loading',step:'commentRows'}
      const rowSel=row+',[data-comment-id],[data-reply-id],[data-role=reply-item]'
      const userSel='.nickname,.nick-name,.nick_name,.user-name,.comment-nickname,.author-name,[data-role=nickname]'
      const bodySel='.comment-content,.comment_content,.comment-text,.reply-content,.content,[data-role=content]'
      const badge='.author-tag,.author-label,.author-badge,[data-role=author-tag]'
      const actions='button,[role=button],.actions,.operations,.operation,.comment-actions,.reply-btn,.more,.like-count'
      const entries=new Map(),rows=[],keys=new Map(),groups=new Set(),counts=new Set()
      let invalid=0
      const own=(el,s)=>all(el,s).find(n=>n.closest(rowSel)===el)
      for(const el of within(root,rowSel)){
        const user=own(el,userSel),cell=own(el,bodySel)
        if(user&&cell&&!cell.contains(user)&&!cell.querySelector(rowSel+','+children))
          entries.set(el,{user,cell,clock:own(el,'time,.time,.comment-time,.date'),mine:text(own(el,badge))==='作者'})
      }
      // Generated classes. Require a date in a distinct name header, an
      // avatar and a separate body. Never interpret the nickname as a badge.
      const date=/^20\d\d[年/.-]\d{1,2}[月/.-]\d{1,2}日?\s+\d{1,2}:\d\d(?::\d\d)?$/
      const inside=n=>{for(let p=n;p&&p!==root;p=p.parentElement)if(entries.has(p))return p}
      const fields='div,span,p,time,small,strong,a,b,em,i'
      const ignored=actions+',form,[contenteditable=true],[role=dialog]'
      const clocks=within(root,fields).filter(e=>!e.children.length&&!e.closest(ignored)&&date.test(text(e)))
      for(const clock of clocks){
        if(entries.has(clock.closest(rowSel))||entries.get(inside(clock))?.cell.contains(clock))continue
        let head=clock.parentElement
        while(head&&head!==root&&text(head)===text(clock))head=head.parentElement
        if(!head||head===root)continue
        // A name may be an unwrapped text node. A standalone author
        // marker must follow a distinct name and precede the timestamp.
        const names=[]
        const collectName=n=>{
          if(n.nodeType===3){
            if(n.textContent.trim())names.push({value:n.textContent.trim(),node:n.parentElement})
          }else if(n.nodeType===1&&visible(n)&&!n.matches('img,svg,'+actions)){
            if(n.matches(userSel)||!n.children.length){
              if(text(n))names.push({value:text(n),node:n})
            }else for(const child of n.childNodes)collectName(child)
          }
        }
        for(const n of head.childNodes){
          if(n===clock||n.contains(clock))break
          collectName(n)
        }
        if(!names.length||names.length>2||names.length===2&&names[1].value!=='作者')continue
        const user=names[0].node
        for(let el=head.parentElement;el&&el!==root;el=el.parentElement){
          if(entries.has(el))break
          const avatar=all(el,'img,.avatar,[class*="avatar"],[style*="background-image"]').find(n=>n.compareDocumentPosition(head)&4)
          if(!avatar)continue
          let cell
          for(let p=head;p&&p!==el;p=p.parentElement){
            const next=p.nextElementSibling
            if(next&&visible(next)&&!next.matches(actions+','+children)&&!next.querySelector(rowSel+','+children)){
              cell=next;break
            }
          }
          if(!cell||cell.contains(clock)||all(cell,'time').length)break
          entries.set(el,{user,cell,avatar,clock,name:names[0].value,mine:names.length===2})
          break
        }
      }
      const nodes=[...entries.keys()].sort((a,b)=>a.compareDocumentPosition(b)&4?-1:1)
      for(const el of within(root,rowSel))if(!entries.has(el)&&!nodes.some(n=>el.contains(n)))invalid++
      const outside=s=>within(root,s).filter(e=>!inside(e)&&!e.closest(rowSel))
      // Restrict totals to the area between the active tab and the
      // first row. Accept generated classes only with an explicit unit.
      const counter='.comment-count,.comment-header,.comment-title,.comment-total,[data-role=comment-count]'
      const first=nodes[0]
      for(const el of outside(counter+',h3,[role=tab],div,p,span,strong,small,b')){
        if(first&&(!(el.compareDocumentPosition(first)&4)||el.contains(first)))continue
        if(el!==tab&&el.closest(ignored+','+userSel+',.comment-text,.comment-content,.reply-content'))continue
        const s=text(el).replace(/[\s,，]/g,'')
        const m=s.match(/^(?:共(\d{1,9})条评论|(?:全部)?评论[:：]?[（(]?(\d{1,9})[）)]?)$/)
        if(m)counts.add(Number(m[1]||m[2]))
        else if(el.matches(counter)&&/^(?:共)?\d{1,9}条?$/.test(s))counts.add(Number(s.match(/\d+/)[0]))
      }
      const empty=!nodes.length&&!invalid&&outside('.empty,.empty-tip,.comment-empty,.no-comment,.no-comments,[data-role=empty]').some(e=>/^(?:暂无评论|还没有评论|暂无留言|暂时没有评论)[。！!]?$/.test(text(e)))
      if(!nodes.length&&(!empty||[...counts].some(Boolean)))return pending
      const ended=empty||outside('.no-more,.end,.list-end,.comment-end').some(e=>/^(没有更多|暂无更多|到底了|已到底)/.test(text(e)))
      if(counts.size>1)invalid++
      const total=empty?0:counts.size===1?[...counts][0]:null
      const owner=el=>{
        const outer=inside(el.parentElement)
        if(outer)return outer
        const group=el.closest(thread)
        if(group)return nodes.find(n=>group.contains(n))
        // Some builds indent only the avatar, leaving sibling row
        // boxes aligned. Only attach within the same visible group.
        const indent=main=>{
          const a=entries.get(el)?.avatar||el,b=entries.get(main)?.avatar||main
          return a.getBoundingClientRect().left>b.getBoundingClientRect().left+8||
            el.getBoundingClientRect().left>main.getBoundingClientRect().left+8
        }
        if(entries.get(el)?.avatar){
          for(let prev=el.previousElementSibling;prev&&entries.get(prev)?.avatar;prev=prev.previousElementSibling){
            if(indent(prev))return prev
          }
        }
        // A main row and an indented reply container may be siblings.
        // Never attach an author to a comment by name or adjacency alone.
        for(let p=el.parentElement;p&&p!==root;p=p.parentElement){
          const main=p.firstElementChild
          if(main===el)continue
          if(entries.has(main)&&main.parentElement===p&&!main.contains(el)&&el.parentElement!==p&&
             (el.closest(children)||indent(main)))return main
        }
      }
      for(const el of nodes){
        const {user,cell,clock,mine}=entries.get(el)
        const par=owner(el),nested=par&&par!==el||el.closest(children)||el.matches('.reply-item,.reply_item,.sub-comment-item,[data-role=reply-item]')
        const pid=el.dataset.parentId==='0'?'':el.dataset.parentId
        const parent=nested?keys.get(par):pid?'id:'+pid:''
        if(nested&&!parent||pid&&(parent!=='id:'+pid||!rows.some(r=>r.key===parent&&!r.parent))){invalid++;continue}
        const name=entries.get(el).name||text(user),uid=user.dataset?.userId||el.dataset.userId||''
        const body=visibleContent(cell,actions)
        if(!name||!body||body.length>12000){invalid++;continue}
        const raw=el.dataset.commentId||el.dataset.replyId||el.id.match(/^comment[-_](\w+)$/)?.[1]
        const id=/^[\w-]{1,160}$/.test(raw||'')?raw:''
        const key=rowKey(id,parent,uid||name,body)
        keys.set(el,key)
        const likes=text(own(el,'.like-count,.like_count,.like .count'))
        rows.push(id&&knownIds.has(id)?{key,parent,uid,known:true}:
          {key,parent,uid,name,body,mine,likes:/^\d+$/.test(likes)?Number(likes):0,published:text(clock)})
      }
      if(!rows.length&&!empty)return pending
      for(const b of within(root,'button,[role=button],.show-more,.more-replies,.reply-more,.expand,span')){
        if(b.matches('span')&&(!inside(b)&&!b.closest(thread+','+children)||b.closest('button,[role=button]')))continue
        if(b.closest('form,.comment-content,.comment-text,.reply-content,[data-role=content]')||
          entries.get(inside(b))?.cell.contains(b)&&!b.matches('button,[role=button]')||!/^(?:(?:展开|查看|加载)(?:全部|更多)?(?:\d+条?)?回复|更多回复|展开更多)$/.test(text(b).replace(/\s/g,'')))continue
        const key=keys.get(inside(b)||owner(b))
        if(key)groups.add(key)
        else invalid++
      }
      const result={status:'reading',rows,invalid,groups:[...groups],total,title:'',empty,ended,more:groups.size}
      if(nodes.length&&(state.skip===-3||(state.skip??-1)===-1&&!ended)){
        // Page within the comment viewport, leaving the work rail intact.
        const rewind=state.skip===-3,anchor=rewind?nodes[0]:nodes.at(-1)
        let viewport=anchor.parentElement
        while(viewport&&root.contains(viewport)){
          if(viewport.clientHeight&&viewport.scrollHeight>viewport.clientHeight+3&&
            /auto|scroll|overlay/.test(viewport.ownerDocument.defaultView.getComputedStyle(viewport).overflowY))break
          viewport=viewport.parentElement
        }
        if(viewport&&root.contains(viewport))viewport.scrollTop=rewind?0:viewport.scrollTop+Math.ceil(viewport.clientHeight*.75)
        else anchor.scrollIntoView({block:rewind?'start':'end',behavior:'instant'})
      }
      if(state.skip>=0&&!state.cooldown&&groups.size){
        const target=state.target||result.groups[state.skip]
        if(groups.has(target))result.attempt=target
      }
      return result
    }
    // Video comment management is a two-pane page. The URL identifies
    // the inbox, never the work. Resolve the rail and the header separately.
    function manager(){
      const diag={managerCards:0,matchedCards:0,headers:0,ids:0,commentRows:0}
      const wait=step=>probe||picking?{status:'awaitWork',step,diag}:{status:'other'}
      const normalize=s=>String(s||'').normalize('NFC').replace(/[\u200b\ufeff]/g,'').replace(/\s+/g,' ').trim()
      const label=e=>normalize(text(e))
      const target=normalize(job.expectedTitle)
      const stamp=s=>{
        const m=normalize(s).match(/^(20\d\d)[./年-](\d\d?)[./月-](\d\d?)日?\s+(\d\d?):(\d\d)(?::(\d\d))?$/)
        if(!m)return ''
        const [,y,mo,d,h,mi,ss]=m
        const v=y+'-'+mo.padStart(2,'0')+'-'+d.padStart(2,'0')+' '+h.padStart(2,'0')+':'+mi+(ss?':'+ss:'')
        return new Date(Date.UTC(+y,+mo-1,+d,+h,+mi,+(ss||0))).toISOString().replace('T',' ').startsWith(v)?v:''
      }
      const when=stamp(job.expectedPublished)
      const sameTime=v=>v&&v.slice(0,16)===when.slice(0,16)&&(v.length!==19||when.length!==19||v===when)
      if(!target||!when)return wait('managerSelect')
      const excluded=row+',form,[role=dialog],.comment-content,.reply-content,[contenteditable=true]'
      const leaves=nodes=>nodes.filter(n=>!nodes.some(x=>n!==x&&n.contains(x)))
      const after=(a,b)=>!!(a.compareDocumentPosition(b)&Node.DOCUMENT_POSITION_FOLLOWING)
      const elements=(body,rx)=>leaves(Array.from(body.querySelectorAll('*')).filter(e=>
        rx.test(normalize(e.textContent))&&visible(e)&&!e.closest(excluded)&&rx.test(label(e))))
      const active=e=>e.matches('[aria-selected=true],[aria-current=true],[aria-current=page]')||
        [...e.classList].some(c=>/(^|[-_])(selected|active|current)$/i.test(c))
      const tabOff=e=>(e.closest('[role=tab],button')||e).getAttribute('aria-selected')==='false'
      const regions=[]
      for(const {node,page} of trees){
        if(page.href!==u.href)continue
        if(all(node,'[aria-busy=true],.loading-mask,.weui-loading-mask,.el-loading-mask').length)return wait('managerLoading')
        const videos=elements(node,/^全部视频(?:\s*[（(]?\d+[)）]?)?$/)
        const tabs=elements(node,/^全部评论(?:\s*[（(]?\d+[)）]?)?$/)
        const empty=elements(node,/^(?:视频号助手\s*[·•・]\s*评论|请(?:在左侧|先)?选择(?:一个|一条)?(?:视频|作品)(?:查看评论)?)$/)
        if(!videos.length&&!tabs.length&&!empty.length)continue
        if(!videos.length)return wait('managerSelect')
        if(videos.length!==1||tabs.length+empty.length>1)return wait('managerLoading')
        const [v]=videos,[tab]=tabs
        if(tab&&tabOff(tab))return wait('managerFilter')
        const [video]=elements(node,/^视频$/),[pictures]=elements(node,/^图文$/)
        if(video&&tabOff(video)||pictures&&active(pictures.closest('[role=tab]')||pictures)||
           !u.searchParams.has('isImageMode')&&(!video||!active(video.closest('[role=tab]')||video)))return wait('managerMode')
        const filters=elements(node,/^(?:仅未回复|未回复|已回复|精选|已精选|待处理|未读)(?:评论)?$/)
        if(filters.some(e=>!tab||active(e.closest('[role=tab]')||e)))return wait('managerFilter')
        // Without a selection the right pane is just a watermark. The
        // "all comments" tab does not exist until a video has been chosen.
        let marker=tab||empty[0]
        if(!marker&&elements(node,/^评论管理$/).length){
          // A decorative watermark can be rendered by CSS. Accept a
          // genuinely empty adjacent pane only in a visible two-column layout.
          for(let rail=v.parentElement;rail&&rail.parentElement;rail=rail.parentElement){
            const pane=rail.nextElementSibling
            if(!pane||!visible(pane)||label(pane)||!rail.querySelector('img,video,[class*="cover"]')||
               pane.querySelector('input,button,a,form,textarea,iframe,[aria-busy=true],.loading,'+row))continue
            const a=rail.getBoundingClientRect(),b=pane.getBoundingClientRect()
            if(a.width>120&&a.height>150&&b.width>=a.width&&b.height>150&&b.left>=a.right-2&&
               Math.abs(a.top-b.top)<32){marker=pane;break}
          }
        }
        if(!marker)return wait('managerLoading')
        let common=marker.parentElement
        while(common&&!common.contains(v))common=common.parentElement
        if(!common)return wait('managerLoading')
        const branch=e=>{
          while(e.parentElement&&e.parentElement!==common)e=e.parentElement
          return e
        }
        regions.push({left:branch(v),right:branch(marker),tab,marker})
      }
      if(regions.length!==1)return wait('managerLoading')
      const [{left,right,tab,marker}]=regions
      if(!left||!right||left===right||left.contains(marker)||right.contains(left))return wait('managerLoading')
      diag.emptyPanel=tab?0:1
      const clocks=part=>elements(part,/^20\d\d[./年-].*\d:\d\d(?::\d\d)?$/).filter(n=>stamp(label(n)))
      // In compact cards the timestamp is sometimes a text node
      // immediately followed by a counter in the same container.
      const whenOf=el=>stamp(label(el))||stamp(Array.from(el.childNodes)
        .filter(n=>n.nodeType===3).map(n=>n.textContent).join(' ').replace(/[|｜]\s*$/,''))
      const times=leaves(Array.from(left.querySelectorAll('*')).filter(e=>
        /^20\d\d[./年-]/.test(normalize(e.textContent))&&visible(e)&&!e.closest(excluded)&&whenOf(e)))
      const heads=tab?clocks(right).filter(n=>after(n,tab)):[]
      diag.managerCards=times.length
      diag.headers=heads.length
      if(!times.length||tab&&heads.length!==1)return wait('managerLoading')
      const titles=part=>leaves(Array.from(part.querySelectorAll('*')).filter(el=>
        normalize(el.textContent)===target&&visible(el)&&!el.closest(excluded)&&label(el)===target))
      let header
      if(tab){
        // The header must have its own title and time, outside comment rows.
        const head=heads[0],names=titles(right).filter(e=>after(e,head)&&!e.contains(head))
        if(names.length!==1||!sameTime(stamp(label(head))))return wait('managerSelect')
        header=head.parentElement
        while(header&&header!==right&&!header.contains(names[0]))header=header.parentElement
        if(!header||header===right||header.contains(tab))return wait('managerLoading')
        while(header.parentElement!==right&&!header.parentElement.contains(tab))header=header.parentElement
      }
      const cardFor=clock=>{
        let card=clock.parentElement,found
        while(card&&card!==left){
          if(times.some(t=>t!==clock&&card.contains(t)))break
          if(card.querySelector('img,video,[style*="background-image"],[class*="cover"],[class*="thumb"]')||
            card.matches('li,article,[role=option],[data-feed-id],[data-object-id],.feed-item,.video-item,[data-role=work-item]')){
            if(!found||active(card)||card.matches('[aria-selected],[data-feed-id],[data-object-id]'))found=card
          }
          card=card.parentElement
        }
        return found
      }
      const cards=times.map(cardFor)
      const matches=times.filter((time,i)=>sameTime(whenOf(time))&&cards[i]&&
        titles(cards[i]).filter(n=>after(n,time)&&!n.contains(time)).length===1)
      diag.matchedCards=matches.length
      if(matches.length!==1)return wait(tab?'managerSelect':matches.length?'managerAmbiguous':'managerManual')
      const clock=matches[0],card=cards[times.indexOf(clock)]
      if(tab&&(card.getAttribute('aria-selected')==='false'||cards.some(e=>e&&e!==card&&active(e))))return wait('managerSelect')
      const counters=elements(card,/^(?:(?:全部)?评论(?:数)?\s*[:：]?\s*)?[\d,]+$/).filter(n=>after(clock,n)&&
        !n.closest('a,button,[role=button]')&&!n.contains(clock)&&!n.closest('.like,.share,.views,.play-count'))
      const count=n=>Number(label(n).replace(/^(?:全部)?评论(?:数)?\s*[:：]?\s*/,'').replace(/,/g,''))
      if(counters.length===1){
        const el=counters[0],v=count(el)
        if(Number.isInteger(v)&&v>=0&&v<=100000000&&
           (/评论/.test(label(el))||el.closest('.comment-count,[data-role=comments],[aria-label*="评论"]')||
             el.parentElement?.querySelector('svg,i,[class*="comment"]')))diag.managerCount=v
      }
      // Only the selected rail entry and the independent work header may
      // provide a work ID. Never use comment links, an index or the total.
      const ids=new Set()
      for(const block of header?[card,header]:[card]){
        for(const node of [block,...all(block,'[data-feed-id],[data-object-id],a[href]')]){
          if(node.closest(excluded))continue
          for(const name of ['data-feed-id','data-object-id'])if(node.hasAttribute(name))ids.add(node.getAttribute(name))
          if(!node.matches('a[href]'))continue
          let link
          try{link=new URL(node.href,u)}catch{continue}
          if(link.origin!==u.origin||link.username||link.password||
            !(feed(link.pathname)||/^\/platform\/(?:post|video|work|feed|content)\/detail\/?$/.test(link.pathname)))continue
          const values=idsOf(link)
          if(values.length>1)return {status:'other'}
          for(const id of values)ids.add(id)
        }
      }
      diag.ids=ids.size
      diag.commentRows=tab?all(right,row).filter(e=>after(tab,e)).length:0
      const [id]=ids
      if(ids.size>1||ids.size&&(!valid(id)||id[0]==='0'||job.item&&id!==job.item))return {status:'other'}
      // A catalogue with no work ID needs a second, independent connection
      // to the selected creator. Counters are never evidence of identity.
      const context=job.catalogue
      if(context){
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
        const onWork=el=>right.contains(el)||left.contains(el)||el.contains(left)||el.contains(right)
        for(const {node} of trees){
          for(const id of readProfile(node,excluded+','+list,onWork))owners.add(id)
        }
        diag.accountFound=1
        diag.accountMatch=+(owners.size===1&&owners.has(context.channel))
        if(owners.size&&!diag.accountMatch)return {status:'accountChanged',diag}
      }
      if(!tab){
        // This action is separate from both the read-only probe and the
        // verified comment reader. Never select from an active detail pane.
        if(!probe&&!picking)return {status:'other'}
        if(!after(left,right)||label(right)!==label(marker)||all(right,row+','+list+',form,button,textarea').length||
           cards.some(e=>e&&active(e)))return wait('managerManual')
        const title=titles(card).find(e=>after(e,clock)&&!e.contains(clock))
        const blocked='a,button,input,select,textarea,label,form,[form],[role=link],[role=menuitem],[role=dialog],[disabled],[aria-disabled=true],[contenteditable],.delete,.edit,.publish,.like,.share,.reply'
        const danger=/删除|回复|发送|写评论|发表评论|发表视频|点赞|分享|编辑|提交|置顶|评论权限|取消|下架|举报|delete|submit|publish(?!ed)|reply|remove|like-btn/i
        const canSelect=()=>{
          if(!title||!visible(title)||title.ownerDocument!==document||typeof title.click!=='function'||
             !card.contains(title)||!left.contains(card)||!visible(card)||!visible(clock)||title.closest(blocked)||
             title.querySelector(blocked+',svg,img,[role=button],[hidden],[aria-hidden=true],[inert]')||
             Array.from(title.children).some(e=>!visible(e))||label(title)!==target||!sameTime(whenOf(clock)))return false
          for(let e=title;e&&e!==left;e=e.parentElement){
            if(danger.test([e.getAttribute('aria-label'),e.title,e.getAttribute('data-action'),e.className].join(' ')))return false
          }
          return true
        }
        if(!canSelect())return wait('managerManual')
        // No URLs, text or identifiers in the diagnostic sent to the client.
        // The selection stamp is kept only inside the extension for this job.
        const candidate=JSON.stringify([times.length,times.indexOf(clock),whenOf(clock),id||''])
        if(probe)return {...wait('managerMatch'),candidate}
        if(job.managerPick!==candidate)return wait('managerManual')
        title.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'})
        // Scrolling may recycle virtualized rows or bring up an overlay.
        const fresh=amuWxv({...job,probe:true},state)
        if(fresh.status!=='awaitWork'||fresh.candidate!==candidate){
          if(fresh.status==='bound')return wait('managerLoading')
          return fresh.step==='managerMatch'?wait('managerManual'):fresh
        }
        styles=new WeakMap()
        if(!canSelect()||location.href!==u.href)return wait('managerManual')
        const r=title.getBoundingClientRect(),x=r.left+r.width/2,y=r.top+r.height/2
        for(let el=title;el;){
          const scope=el.getRootNode(),hit=scope.elementFromPoint?.(x,y)
          if(!hit||!el.contains(hit)||hit.closest(blocked))return wait('managerManual')
          el=scope.host
        }
        title.click()
        diag.selectionClicks=1
        return {...wait('managerOpening'),clicked:true,clickedItem:id||''}
      }
      if(picking)return wait('managerLoading')
      const local=!ids.size&&!job.item
      if(job.localRead&&!local)return {status:'other'}
      if(!ids.size&&!local&&(job.requireTitle||!active(card)))return wait('managerId')
      if(local){
        if(!context?.channel)return wait(job.allowLocal?'managerAccount':'managerId')
        if(!job.allowLocal||!probe&&!job.localRead)return {status:'other'}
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
        const cover=context.cover
        diag.coverMatch=+(!!cover&&coverPath(card)===cover&&coverPath(header)===cover&&
          !cards.some(c=>c&&c!==card&&coverPath(c)===cover))
        // A manager may resize covers and omit the account label. Compare
        // two other independently dated titles, not their list positions.
        const corroborated=new Set()
        for(let i=0;i<cards.length;i++){
          const other=cards[i]
          if(!other||other===card)continue
          const date=whenOf(times[i]).slice(0,16)
          const pair=context.others.filter(([name,at])=>at.slice(0,16)===date&&
            Array.from(other.querySelectorAll('*')).some(n=>after(n,times[i])&&!n.contains(times[i])&&
            normalize(n.textContent)===normalize(name)&&visible(n)&&label(n)===normalize(name)))
          if(pair.length===1)corroborated.add(JSON.stringify(pair[0]))
        }
        diag.relatedMatches=corroborated.size
        if(!diag.accountMatch&&!diag.coverMatch&&diag.relatedMatches<2)return wait('managerEvidence')
      }
      const item=id||job.item
      if(all(right,'[data-feed-id],[data-object-id]').some(el=>['data-feed-id','data-object-id'].some(k=>
         el.hasAttribute(k)&&el.getAttribute(k)!==item)))return {status:'other'}
      if(right.closest('.mixed-comments,[data-scope=all]')||all(right,'.mixed-comments,[data-scope=all]').length)return wait('managerSelect')
      const lists=all(right,list).filter(e=>after(tab,e)&&!e.closest(row))
      if(lists.filter(e=>!lists.some(n=>n!==e&&n.contains(e))).length>1)return wait('managerSelect')
      if(probe)return {status:'bound',item,manager:true,localMatch:local,managerCount:diag.managerCount,diag}
      const output=managementRows(right,tab)
      if(output.status==='loading')return {...output,diag}
      return local?{...output,localMatch:true,diag}:output
    }
    if(management(u))return manager()
    if(!panels.length)return {status:'loading'}
    if(panels.length!==1)return {status:'other'}
    const {root,roots,tree:{hosts,page,outer}}=panels[0]
    // The dashboard also has a global comment inbox. Only the currently
    // mounted, single-work panel can establish identity. Repeat on every call.
    const detail='.feed-detail,.video-detail,.work-detail,.post-detail,.comment-drawer,.comment-dialog,[role=dialog],[data-role=feed-detail],[data-role=work-detail]'
    const scope=root.closest(detail)||root
    const lists=roots.filter(e=>e.matches(list))
    if(lists.filter(e=>!lists.some(x=>x!==e&&x.contains(e))).length>1)return {status:'other'}
    const inbox='.all-comments,.mixed-comments,[data-scope=all],[data-role=all-comments]'
    if([root,...hosts].some(e=>e.closest(inbox))||all(root,inbox).length)return {status:'unbound'}
    const attrs=e=>['data-object-id','data-feed-id'].filter(k=>e.hasAttribute(k)).map(k=>e.getAttribute(k))
    const evidence=new Set(idsOf(page))
    for(const el of [...roots,scope])for(const id of attrs(el))evidence.add(id)
    const catalogue='.feed-item,.video-item,.work-item,.post-item,.feed-list,.work-list,.video-list,[data-role=work-item]'
    const inDetail=e=>!e.closest(row+','+catalogue)&&(!e.closest(detail)||e.closest(detail)===scope)
    const mixed=[],workLinks=[]
    if(creator){
      for(const a of all(scope,'a[href]')){
        const perRow=a.closest(row)&&a.matches('.feed-title,.work-title,.feed-cover,.work-cover,[data-role=work-link]')&&
          !a.closest('.comment-content,.comment-text,.reply-content,.content,[data-role=content]')
        if(!perRow&&!inDetail(a))continue
        let href
        try{href=new URL(a.href,u.href)}catch{continue}
        if(href.origin!==u.origin||href.username||href.password||
          !(feed(href.pathname)||platform(href.pathname)&&/\/(?:detail|feed|post|video)\/?$/.test(href.pathname)))continue
        const ids=idsOf(href)
        if(ids.length>1)return {status:'other'}
        if(ids.length){
          if(perRow)mixed.push(ids[0])
          else{
            evidence.add(ids[0])
            if(text(a))workLinks.push(a)
          }
        }
      }
    }
    if(!evidence.size)return {status:'unbound'}
    const [item]=evidence
    if(evidence.size!==1||!valid(item)||job.item&&job.item!==item||[...mixed,...outer].some(id=>id!==item))return {status:'other'}
    const conflicting=e=>attrs(e).some(id=>id!==item)
    for(const el of [root,...hosts])for(let n=el;n;n=n.parentElement)if(conflicting(n))return {status:'other'}
    if(all(root,'[data-object-id],[data-feed-id]').some(conflicting))return {status:'other'}
    const titleRequired=!job.item||job.requireTitle
    if(titleRequired||job.expectedTitle){
      const normalize=s=>s.normalize('NFC').trim().replace(/\s+/g,' ')
      const titleSel='.feed-title,.work-title,.post-title,.video-title,.detail-title,[data-role=work-title],[data-role=feed-title]'
      const titles=all(scope,titleSel).filter(inDetail)
      if(!titles.length&&scope!==root){
        // Only fall back to the detail's own link, already verified to
        // identify this single work. Card titles and comment text cannot bind.
        titles.push(...workLinks)
      }
      const expected=typeof job.expectedTitle==='string'&&normalize(job.expectedTitle)
      if(!expected||titles.length>1||titleRequired&&!titles.length||titles.length&&!text(titles[0]))return {status:'unbound'}
      if(titles.length&&normalize(text(titles[0]))!==expected)return {status:'other'}
      // A surrounding detail header can contradict, but cannot supply, the
      // embedded panel's own title.
      for(const host of hosts){
        const wrapper=host.closest(detail)
        if(wrapper&&all(wrapper,titleSel).some(e=>!e.closest(row+','+catalogue)&&normalize(text(e))!==expected))return {status:'other'}
      }
    }
    const outside=s=>all(root,s).filter(e=>!e.closest(row))
    const hints=outside('.empty,.empty-tip,.comment-tips,.no-comment,.comment-empty,.no-comments')
    if(hints.some(e=>restricted(text(e))))return {status:'restricted'}
    if(hints.some(isGate))return {status:'login'}
    if(probe)return {status:'bound',item}
    const nodes=all(root,row)
    const empty=!nodes.length&&outside('.empty,.empty-tip,.comment-empty,.no-comment,.no-comments,[data-role=empty]').some(e=>/^(?:暂无评论|还没有评论|暂无留言|暂时没有评论)(?:[，,。～!！].*)?$/.test(text(e)))
    if(!nodes.length&&!empty)return {status:'loading'}
    const heads='.comment-count,.comment-header,.comment-title,.comment-total,[data-role=comment-count]'
    const labels=outside(heads)
    if(root.previousElementSibling?.matches(heads)&&visible(root.previousElementSibling))labels.push(root.previousElementSibling)
    const totals=new Set()
    for(const label of labels){
      const s=text(label).replace(/[\s,，]/g,'')
      const m=s.match(/^(?:(?:全部)?评论[:：]?[（(]?|共)?(\d+)(?:[)）]|条评论|条)?$/)
      if(m)totals.add(Number(m[1]))
    }
    if(empty&&labels.some(e=>/[1-9]/.test(text(e))))return {status:'loading'}
    if(empty)totals.add(0)
    const total=totals.size===1?[...totals][0]:null
    const ended=empty||outside('.no-more,.end,.list-end,.comment-end').some(e=>/^(?:没有更多|暂无更多|到底了|已到底)/.test(text(e)))
    const rows=[],keys=new Map(),anchors=new Set()
    let invalid=0
    const remember=(el,key,parent)=>{keys.set(el,key);if(!parent)anchors.add(key)}
    const own=(e,s)=>all(e,s).find(x=>x.closest(row)===e)
    const owner=e=>e.parentElement.closest(row)||e.closest(thread)?.querySelector(row)
    for(const el of nodes){
      const parentId=el.dataset.parentId==='0'?'':el.dataset.parentId
      const nested=el.parentElement.closest(row)||el.closest(children)||el.matches('.reply-item,.reply_item,.sub-comment-item')
      const parent=nested?keys.get(owner(el)):parentId?'id:'+parentId:''
      if((nested&&!parent)||(parentId&&(parent!=='id:'+parentId||!anchors.has(parent)))){invalid++;continue}
      const id=el.dataset.commentId||el.dataset.replyId||el.id.match(/^comment[-_](\w+)$/)?.[1]
      let key=/^[\w-]{1,160}$/.test(id||'')?'id:'+id:''
      const user=own(el,'.nickname,.nick-name,.nick_name,.user-name,.comment-nickname,.author-name,[data-role=nickname]')
      const uid=user?.dataset.userId||el.dataset.userId||''
      if(key&&knownIds.has(id)){
        remember(el,key,parent);rows.push({key,parent,uid,known:true});continue
      }
      const name=text(user)
      const cell=own(el,'.comment-content,.comment_content,.comment-text,.reply-content,.content,[data-role=content]')
      if(!name||!cell||cell.contains(user)||cell.querySelector(row+','+children)){invalid++;continue}
      const body=visibleContent(cell,'.reply-btn,.more')
      if(!body||body.length>12000){invalid++;continue}
      if(!key)key=rowKey('',parent,uid||name,body)
      remember(el,key,parent)
      const mine=text(own(el,'.author-tag,.author-label,.author-badge,[data-role=author-tag]'))==='作者'
      const likes=text(own(el,'.like-count,.like_count,.like .count'))
      rows.push({key,parent,uid,name,body,mine,likes:/^\d+$/.test(likes)?Number(likes):0,published:text(own(el,'time,.time,.comment-time,.date'))})
    }
    const groups=[],buttons=[]
    const avoid='a,[role=link],form,[type=submit],[form],[contenteditable=true],[aria-disabled=true],[disabled],.content,.comment-content,.comment_content,.comment-text,.reply-content,[data-role=content]'
    const expand=b=>!b.closest(avoid)&&!b.parentElement?.closest('button,[role=button]')&&
      !b.querySelector('a,button,form,input,textarea,[role=button],[contenteditable=true]')&&
      !/发送|发表|发布|删除|编辑|点赞|置顶|举报/.test((b.getAttribute('aria-label')||'')+(b.getAttribute('title')||''))&&
      /^(?:(?:展开|查看|加载)(?:全部|更多)?(?:\d+条?)?回复|更多回复|展开更多)$/.test(text(b).replace(/\s/g,''))
    for(const b of all(root,'button,[role=button],.show-more,.more-replies,.reply-more,.expand').filter(expand)){
      const key=keys.get(owner(b))
      if(!anchors.has(key)){invalid++;continue}
      if(!groups.includes(key)){groups.push(key);buttons.push(b)}
    }
    const title=document.title.replace(/\s*[-_]\s*(?:微信)?视频号.*$/,'').slice(0,140)
    const result={status:'reading',rows,invalid,groups,total,title,empty,ended,more:groups.length}
    const skip=state.skip??-1
    if(skip===-3)root.scrollIntoView({block:'start',behavior:'instant'})
    if(skip===-1&&!ended){
      const last=nodes.at(-1)
      last.scrollIntoView({block:'end',behavior:'instant'})
      for(let n=last.parentElement;n;n=n.parentElement){
        if(n.scrollHeight>n.clientHeight+3&&/auto|scroll|overlay/.test(getComputedStyle(n).overflowY)){
          n.scrollTop+=Math.ceil(n.clientHeight*.7);break
        }
      }
    }
    if(skip<0)return result
    const index=state.target?groups.indexOf(state.target):skip, b=buttons[index]
    if(!b)return result
    b.scrollIntoView({block:'center',behavior:'instant'})
    if(state.cooldown)return result
    result.attempt=groups[index]
    // Embedded panels are read-only. Keep collapsed replies outstanding for
    // the existing manual expansion prompt, never treat them as collected.
    if(hosts.length)return result
    styles=new WeakMap()
    const r=b.getBoundingClientRect(),hit=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2)
    if(b.isConnected&&visible(b)&&!b.disabled&&expand(b)&&hit&&b.contains(hit)&&!hit.closest(avoid)){
      b.click();result.clicked=groups[index]
    }
    return result
  }

  const dy = job.platform === 'dy'
  const here = new URL(location.href)
  if (here.origin !== (dy ? 'https://www.douyin.com' : 'https://www.xiaohongshu.com')) return {status:'other'}
  const id = dy ? (here.searchParams.get('modal_id') || here.pathname.match(/^\/(?:video|note)\/(\d+)/)?.[1])
                : here.pathname.match(/^\/(?:explore|discovery\/item|search_result|user\/profile\/[\w-]+)\/([a-f0-9]{16,32})\/?$/i)?.[1]?.toLowerCase()
  const all = (p,s) => Array.from(p.querySelectorAll(s))
  const shown = el => el && el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden' &&
    (dy || !el.closest('[hidden],[aria-hidden="true"]'))
  const txt = el => (el?.innerText || '').trim()
  const find = (p,s) => all(p,s).find(shown)
  if (!dy && (/^\/(?:login|captcha|verify)(?:\/|$)/.test(here.pathname) ||
      find(document,'.login-container, .login-mask, .login-modal, #login-container, #captcha_container, .captcha-container, .verify-container, iframe[src*="captcha"]')))
    return {status:'login'}
  if (!id || id !== (dy ? job.item : job.item?.toLowerCase())) return {status:'other'}
  const dialogs = all(document,'[role="dialog"], [class*="login-mask"], .login-container, #captcha_container, [class*="captcha_verify"], iframe[src*="captcha"]').filter(shown)
  if (dialogs.some(e=>/验证|验证码|扫码登录|登录后|快速登录|安全检查/.test(txt(e)) || /captcha/.test(e.id) || e.tagName==='IFRAME'))
    return {status:'login'}
  const sel = dy ? '[data-e2e="comment-item"]' : '.comment-item, .comment-item-sub'
  let active,root
  if (dy) {
    active = find(document,'[data-e2e="feed-active-video"]')
    const playing = active?.className?.toString().match(/\bvideo_(\d+)\b/)
    if (playing && playing[1] !== id) return {status:'other'}
    const rootSel = '[data-e2e="comment-list"]'
    root = (active && find(active,rootSel)) || find(document,rootSel)
  } else {
    // During in-site navigation the previous note may still be mounted behind
    // the new detail view. Never borrow a comment list from the background.
    const outer = (p,s) => {
      const visible = all(p,s).filter(shown)
      return visible.filter(e=>!visible.some(wrapper=>e!==wrapper && wrapper.contains(e)))
    }
    const notes = outer(document,'.note-detail-mask, #noteContainer, .note-detail-container')
    if (notes.length>1) return {status:'loading'}
    active = notes[0]
    const lists = outer(active||document,'.comments-container, .comments-el')
    if (lists.length>1) return {status:'loading'}
    root = lists[0]
    const owner = root?.closest('[data-note-id]') || active
    if ([owner,active,root].some(e=>e?.dataset.noteId && e.dataset.noteId.toLowerCase()!==id))return {status:'other'}
    const gates = all(active||document,'.login-guide, .login-btn, .login-tip, .login-panel, .login-prompt, .verify-box')
    if (gates.some(e=>shown(e) && !e.closest(sel) && /登录|验证|扫码/.test(txt(e)))) return {status:'login'}
  }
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
  const nodes = all(root,sel).filter(shown)
  const header = dy && (txt(around.querySelector('.comment-header-inner-container')) || txt(around).slice(0,45))
  const m = dy && header.replace(/[,，]/g,'').match(/(?:全部评论|评论|共)\s*[(（]?\s*(\d+)(?![\d.万千+])/)
  const alt = (icon || (dy && document.querySelector('[data-e2e="feed-comment-icon"]')))?.textContent?.trim().replace(/,/g,'')
  // Read state messages outside the rows. A visitor's comment can itself
  // contain phrases like “暂无评论” or “请先登录” and is never a status.
  const totals = new Set()
  let beforeRows = true
  const controls = 'a,button,form,[role="button"],[contenteditable="true"],.reply-container,.sub-comments'
  const notices = node => {
    if(node.nodeType===3)return node.nodeValue
    if(node.nodeType!==1)return ''
    if(node.matches(sel)){beforeRows=false;return ''}
    if(!shown(node))return ''
    const text=Array.from(node.childNodes,notices).join('')
    // A heading may be unlabelled or split across spans. Only accept a full
    // count phrase inside this comment list, never a button or a comment body.
    if(node!==root && text.length<=48 && /评论/.test(text) && !node.closest(controls) && !node.querySelector(controls)){
      const digits=text.replace(/\s/g,'').replace(/[,，](?=\d{3}(?:\D|$))/g,'')
      const match=node.matches('.total,.comment-total,.comments-title')
        ? digits.match(/^(?:共|全部)?(\d+)(?:条)?评论$/) || digits.match(/^(?:全部)?评论[（(:：]?(\d+)[）)]?$/)
        : beforeRows && digits.match(/^共(\d+)条评论$/)
      if(match)totals.add(Number(match[1]))
    }
    return text
  }
  const tail = (dy ? txt(root) : notices(root)).trim().slice(-120)
  const empty = !nodes.length && (dy ? /暂时没有评论|暂无评论|还没有评论/.test(tail)
    : /(?:暂时|暂时还|目前还|还)?没有评论|暂无评论|还没有人评论|快来抢沙发/.test(tail))
  const total = dy ? (m ? Number(m[1]) : /^\d+$/.test(alt || '') ? Number(alt) : null)
    : totals.size===1 ? [...totals][0] : !totals.size && empty ? 0 : null
  if (!dy && /登录后可?查看更多评论|登录查看更多评论|登录后查看评论|登录后才能查看|请先登录|请完成验证/.test(tail))return {status:'login'}
  if (!dy && !nodes.length && !empty && !total) return {status:'loading'}
  const keys = new Map(), rows = []
  let invalid = 0
  function content(el) {
    if (!el) return ''
    if (!dy) return visibleContent(el,'.tag,.author-tag,.author-label,.date,.interactions,.reply-container,.sub-comments')
    const copy = el.cloneNode(true)
    copy.querySelectorAll('button,script,style,[hidden],[aria-hidden="true"],.expand,.show-more').forEach(x=>x.remove())
    copy.querySelectorAll('img').forEach(x=>x.replaceWith(x.alt || '[图片]'))
    copy.querySelectorAll('br').forEach(x=>x.replaceWith('\n'))
    return copy.textContent.trim().replace(/\u200b/g,'').slice(0,12001)
  }
  function at(el,s) { return all(el,s).find(x=>x.closest(sel)===el && (dy || shown(x))) }
  const replies = '.reply-container, .sub-comments, .comment-item-sub'
  const thread = el => {
    const section = el.closest('.parent-comment')
    return section && all(section,sel).find(x=>shown(x) && !x.closest(replies))
  }
  for (const el of nodes) {
    const info = at(el,dy ? '.comment-item-info-wrap' : '.author-wrapper, .author')
    const author = dy ? info?.querySelector('a[href*="/user/"]') :
      at(el,'.author-wrapper a[href*="/user/profile/"], .author a[href*="/user/profile/"], a.author, a.name') ||
      at(el,'.author-wrapper .name, .author .name, .name, .author')
    const uid = author?.getAttribute('href')?.split('/user/').pop()?.replace(/^profile\//,'').split(/[/?#]/)[0] || ''
    const nativeId = (el.getAttribute('data-comment-id') || el.getAttribute('data-cid') ||
      (dy && info?.querySelector('[data-e2e="video-comment-more"] [id^="tooltip_"]')?.id.match(/^tooltip_(\d{15,24})$/)?.[1]) ||
      el.id.match(/^comment[-_](\w+)$/)?.[1] || '').slice(0,160)
    let parentNode = el.parentElement.closest(sel)
    if (!dy && !parentNode && el.closest(replies)) {
      parentNode = thread(el)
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
    const name = (dy ? txt(author) || content(author) : content(at(el,'.author-wrapper .name, .author .name') || author)).replace(/\s+作者$/,'') || (author?.getAttribute('href')?'昵称未显示':'')
    const cell = dy ? info?.nextElementSibling : at(el,'.content, .comment-content')
    const stats = at(el,dy ? '.comment-item-stats-container' : '.interactions, .info')
    if (!name || !cell || cell.contains(stats) || cell.matches('button,[role="button"]') ||
        (dy && (!stats || !cell.nextElementSibling || cell.nextElementSibling.contains(stats)))) {invalid++;continue}
    const body = content(cell)
    if (!body || body.length>12000) {invalid++;continue}
    // Relative timestamps and likes change between two runs. Keep only the
    // identity, content and occurrence within this thread in the fallback key.
    const key = rowKey(nativeId,parent,uid||name,body)
    keys.set(el,key)
    const date = dy ? cell.nextElementSibling : at(el,'.date')
    const likes = dy ? txt(stats?.querySelector('p span')) : txt(at(el,'.like-wrapper .count, .like .count')).replace(/[,，]/g,'')
    const mine = dy ? all(info,'span, .tag, div').some(e=>e!==author && !e.children.length && txt(e)==='作者' && !e.closest('.meTuPoyz')) || /\s+作者$/.test(txt(author))
      : !!info && all(info,'.tag, .author-tag, .author-label, span').some(e=>shown(e) && e!==author && !e.matches('.name') && (!author?.contains(e) || e.matches('.tag,.author-tag,.author-label')) && txt(e)==='作者')
    const published = txt(dy ? date : (date && find(date,'span:not(.location)')) || date).split(/[·\n]/)[0]
    rows.push({key,parent,name,uid,body,published,mine,likes:/^\d+$/.test(likes)?Number(likes):0})
  }
  const ended = /(?:^|\n)(?:暂时没有更多|没有更多|到底了|暂时没有评论|暂无评论|还没有评论|[-—]\s*THE END\s*[-—])[^\n]{0,10}$/i.test(tail)
    || (!dy && (empty || /(?:没有更多(?:评论|了)?|到底了|[-—\s]*THE END[-—\s]*)[~～。！!]*$/i.test(tail)))
  const title = (!dy && (txt(find(active||around,'#detail-title')) || txt(find(active||around,'.note-content .title, .note-title'))) ||
    document.title.replace(/\s*[-_]\s*(抖音|小红书).*$/,'')).slice(0,140)
  const selector = dy ? 'button.comment-reply-expand-btn, .replyContainer button, .replyContainer [role="button"]' :
    '.show-more, .more-replies, .reply-container .expand, .reply-container .more, .sub-comments .more, .list-container .more, .reply-container button, .reply-container [role="button"]'
  const label = e => txt(e).replace(/\s/g,'')
  const expand = e => shown(e) && !e.closest('.content,.comment-item-info-wrap') && (dy || !e.closest('.comment-content')) &&
    (dy ? /^(?:展开|查看|加载|还有|更多).{0,16}(?:回复|条|更多)$/
        : /^(?:展开|查看|加载|还有|更多)(?:更多|剩余)?(?:[\d,，]+条?)?(?:回复|评论|更多|条)$/).test(label(e))
  // A thread can change from "展开…条回复" to "展开更多" several times.
  // Keep the stable parent key across button replacements and late arrivals.
  const groups = [], buttons = [], known = new Set()
  for(const button of all(root,selector).filter(expand)){
    const parent = button.closest(sel) || (!dy && thread(button))
    const key = keys.get(parent)
    if(!key){invalid++;continue}
    if(known.has(key))continue
    known.add(key)
    groups.push(key)
    buttons.push(button)
  }
  const clash=state.route && m && /^\d+$/.test(alt||'') && Number(alt)!==total
  const result = {status:'reading',rows,total:clash?null:total,invalid,title,more:groups.length,groups,ended,
                  empty,...verified}
  if (dy && (find(document,'#douyin_login_comp_flat_panel, [id^="login-full-panel-"]') ||
      /登录后可?查看更多评论|登录查看更多评论|登录后查看评论/.test(txt(around).slice(-120)))) {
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
    if (!dy && target.closest('a[href], [type="submit"], [contenteditable="true"], form'))return result
    if (target.closest('button,[role=button]') && dy && target.closest('button,[role=button]')!==button) return result
    target.click()
    result.clicked = groups[i]
    return result
  }
  if (!ended) {
    let scroller = root
    while(scroller && !(scroller.scrollHeight>scroller.clientHeight+3 &&
           /auto|scroll|overlay/.test(getComputedStyle(scroller).overflowY))) scroller=scroller.parentElement
    scroller ||= document.scrollingElement || document.documentElement
    const before = scroller.scrollTop
    if (nodes.length) nodes.at(-1).scrollIntoView({block:'center',behavior:'instant'})
    else root.scrollIntoView({block:'start',behavior:'instant'})
    if (scroller.scrollTop<=before+1 && scroller.scrollHeight>scroller.clientHeight)
      scroller.scrollTop = before + Math.floor(scroller.clientHeight*.82)
    result.moved = scroller.scrollTop>before+1
  }
  return result
}

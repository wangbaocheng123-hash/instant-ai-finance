// Run only the locally generated test helper and synthetic pages. No Chrome,
// profile, real service, or saved pairing file is used by this test.
const fs=require('node:fs'),path=require('node:path'),vm=require('node:vm')
const {JSDOM}=require('jsdom')
const assert=require('node:assert/strict')
const [addon,address]=process.argv.slice(2)
assert.equal(new URL(address).hostname,'127.0.0.1')
const trace=[]
const pin='123450001',current='123450002',prev='123450003'
function card(n) {
  return '<li><a href="/video/'+n+'"><img alt="工坊：演示">'+
    (n===pin?'<i aria-label="Tag: 置顶">置顶</i>':'')+'<p>作品 '+n+'</p></a></li>'
}
const home='<div data-e2e="user-info"><h1>工坊</h1>\n抖音号：local.test\n</div>'+
  '<div role="tab" aria-selected="true">作品 3</div><section>日期筛选<div data-e2e="user-post-list"><ul data-e2e="scroll-list">'+
  [pin,current,prev].map(card).join('')+'</ul></div></section>'
function row(id){
  return '<div data-e2e="comment-item" data-comment-id="'+id+'"><div class="comment-item-info-wrap">'+
    '<a href="/user/fixture">测试</a></div><div>问题 '+id+'</div><div>今天</div>'+
    '<div class="comment-item-stats-container">回复</div><div class="replyContainer"></div></div>'
}
function work(id){
  const year=id===pin?'2021':id===current?'2026':'2025'
  return '<div data-e2e="user-info"><a href="/user/demo">工坊</a></div>'+
   '<div data-e2e="detail-video-info"><span data-e2e="detail-video-publish-time">发布时间：'+year+'-01-01 09:01</span></div>'+
   '<div data-e2e="feed-comment-icon">2</div><section><div data-e2e="comment-list">'+row(id)+'\n暂时没有更多评论</div></section>'
}
let page,tab={url:address,status:'complete',windowId:42},polls=0
const chrome={
  runtime:{onMessage:{addListener(){}}},
  tabs:{
    get:async()=>tab,
    update:async(id,{url})=>{
      if(page)page.close()
      const part=url.split('/').pop()
      trace.push(part)
      tab.url=url
      page=new JSDOM('<body>'+(part==='self'?home:work(part))+'</body>',{url,runScripts:'outside-only'}).window
      const p=page.HTMLElement.prototype
      Object.defineProperty(p,'innerText',{get(){return this.textContent}})
      p.getClientRects=()=>[{}]
      p.getBoundingClientRect=()=>({top:0,left:0,width:42,height:16})
      let target
      p.scrollIntoView=function(){target=this}
      page.document.elementFromPoint=()=>target
      if(part===current){
        const root=page.document.querySelector('.replyContainer')
        root.innerHTML='<button class="comment-reply-expand-btn"><span>展开1条回复</span></button>'
        root.querySelector('span').addEventListener('click',()=>{root.innerHTML=row('child')})
      }
      return tab
    }
  },
  windows:{get:async()=>({state:'normal'})},
  scripting:{executeScript:async({func,args})=>{
    assert.ok(++polls<60)
    const result=page.eval('('+func.toString()+')')(...args)
    return [{result}]
  }}
}
const code=file=>fs.readFileSync(path.join(addon,file),'utf8')
const ctx=vm.createContext({chrome,URL,TextEncoder,crypto:require('node:crypto').webcrypto,
    setTimeout:f=>setTimeout(f,3),
    fetch:(url,options)=>{
      assert.equal(url,address)
      options.headers.Origin='chrome-extension://'+'b'.repeat(32)
      return fetch(url,options)
    },importScripts:(...files)=>files.forEach(f=>vm.runInContext(code(f),ctx))})
vm.runInContext(code('worker.js'),ctx)
ctx.collect(address,1).then(()=>{
  assert.deepEqual(trace,['self',pin,current,prev,current])
  page.close()
  console.log('Synthetic helper verified')
}).catch(e=>{console.error(e.message);process.exitCode=1})

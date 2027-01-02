// Exercise browser task snapshots without starting an actual client or browser.
const assert=require('node:assert/strict')
const fs=require('node:fs'),path=require('node:path')
const {JSDOM}=require('jsdom')
const html=fs.readFileSync(path.resolve(__dirname,'../app/index.html'),'utf8')
const page=new JSDOM(html,{runScripts:'outside-only'})
const w=page.window,doc=w.document
const calls=[]
// Leave the initial list request pending. No packets go to the desktop bridge.
w.chrome={webview:{addEventListener(){},postMessage:p=>calls.push(p.op)}}
w.HTMLDialogElement.prototype.showModal=function(){this.open=true}
w.HTMLDialogElement.prototype.close=function(){this.open=false}
w.HTMLElement.prototype.scrollIntoView=function(){}
const update=w.eval(doc.querySelector('script').textContent+`
 platform=work='all'
 platforms={dy:'抖音',bili:'哔哩哔哩',xhs:'小红书',wxv:'视频号',all:'全部平台'}
 list.sites=['dy','bili','xhs','wxv'].map(id=>({id,label:platforms[id]}))
 chosen=list.sites.map(s=>s.id)
 ;(jobs,site='all')=>{platform=site;return updateJobs(jobs)}
`)
const bar=doc.querySelector('#webBar'),result=doc.querySelector('#captureResult')
const text=el=>el.textContent.replace(/\s+/g,' ')
const job=(key,item,extra={})=>({
 key,item,name:{dy:'抖音',bili:'哔哩哔哩',xhs:'小红书',wxv:'视频号'}[item.split(':')[0]],
 title:'模拟作品 '+key,status:'读取主评论',reason:'',main:5,replies:1,total:8,
 added:4,duplicate:2,skipped:0,invalid:0,approximate:0,groups:0,finished:false,...extra
})
const done=(j,extra={})=>({...j,finished:true,status:'需核对',...extra})
async function dismiss(){
 assert.ok(result.open,'the result must be visible until dismissed')
 result.querySelector('[data-act=captureDismiss]').click()
 await Promise.resolve()
 assert.ok(!result.open)
}
async function run(){
 const tabs={key:'list',item:'tabs:list',selected:['dy'],works:[],finished:true,status:'已连接'}
 update([tabs])
 assert.ok(!result.open)
 const a=job('a','dy:12345678',{latest:true,published:'2026-01-01 12:00',title:'模拟 <img> 作品'})
 update([a])
 assert.ok(!bar.classList.contains('hide'))
 assert.match(text(bar),/正在获取/)
 assert.match(text(bar),/已读 6 \/ 8 条 75%/)
 assert.equal(bar.querySelector('progress').value,6)
 assert.equal(bar.querySelector('progress').max,8)
 assert.ok(!result.open)
 update([{...a,status:'核对数量',main:7,added:6}])
 assert.match(text(bar),/核对数量/)
 assert.ok(!result.open,'reading the same number as the page does not finish verification')
 const matched=done(a,{main:7,added:6,status:'数量相符'})
 update([matched])
 assert.ok(result.open)
 assert.match(text(result),/数量相符/)
 assert.equal(result.dataset.tone,'ok')
 assert.match(text(result),/模拟 <img> 作品/)
 assert.equal(result.querySelector('img'),null)
 await dismiss()
 update([{...matched}])
 assert.ok(!result.open,'a repeated snapshot must not open another result')
 bar.querySelector('[data-act=captureReview]').click()
 assert.match(text(result),/数量相符/)
 await dismiss()

 // A new task for the same work is independent of the previous success.
 const retry={...a,key:'again'}
 update([retry])
 assert.ok(!result.open)
 update([done(retry,{reason:'仍有回复未展开'})])
 assert.match(text(result),/少读 2 条/)
 assert.equal(result.dataset.tone,'warn')
 assert.match(text(result),/仍有回复未展开/)
 assert.doesNotMatch(text(result),/数量相符/)
 await dismiss()

 const xhs=job('note','xhs:note',{total:null})
 update([{...xhs,status:'请在浏览器登录或验证'}])
 assert.match(text(bar),/登录或验证/)
 assert.ok(!result.open)
 update([xhs])
 assert.ok(!bar.querySelector('progress').hasAttribute('value'),'unknown totals cannot imply a percentage')
 assert.doesNotMatch(text(bar),/%/)
 update([done(xhs)])
 assert.match(text(result),/页面数量未知/)
 assert.doesNotMatch(text(result),/数量相符/)
 await dismiss()

 const bili=job('video','bili:av1111')
 update([bili])
 update([done(bili,{status:'已停止',reason:'保留已读取的评论。'})])
 assert.match(text(result),/已停止/)
 await dismiss()

 const wxv=job('wx','wxv:creator',{creator:true,bound:false,main:0,replies:0,
   added:0,duplicate:0,total:null,status:'等待浏览器'})
 update([wxv])
 update([done(wxv,{reason:'浏览器未连接，请检查助手是否已加载。'})])
 assert.equal(result.dataset.tone,'bad')
 assert.match(text(result),/获取失败/)
 assert.match(text(result),/浏览器未连接/)
 await dismiss()

 const empty=job('empty','wxv:0002',{main:0,replies:0,added:0,duplicate:0,total:0})
 update([empty])
 update([done(empty,{status:'数量相符'})])
 assert.match(text(result),/数量相符/)
 assert.doesNotMatch(text(result),/数量未知|获取失败|NaN|Infinity/)
 await dismiss()

 // One batch, two works. A result with matching counts but unresolved
 // replies must retain its own warning even when another work succeeds.
 const one={...xhs,key:'one',title:'模拟笔记',total:6}
 const two={...bili,key:'two',title:'模拟视频',total:6,groups:1}
 update([one,two])
 update([done(one,{status:'数量相符'}),two])
 assert.match(text(bar),/已结束 1 \/ 2 个作品/)
 assert.ok(!result.open,'do not present partial progress as the end of a batch')
 update([done(one,{status:'数量相符'}),two],'xhs')
 assert.match(text(bar),/数量相符/)
 assert.match(text(bar),/模拟笔记/)
 assert.doesNotMatch(text(bar),/页面数量未知/)
 update([done(one,{status:'数量相符'}),two],'bili')
 assert.match(text(bar),/正在获取/)
 update([done(one,{status:'数量相符'}),done(two,{reason:'尚有回复待展开'})])
 for(const word of ['模拟笔记','模拟视频','需核对','尚有回复待展开'])assert.ok(text(result).includes(word),word)
 await dismiss()
 // A task may already have failed when the start request returns.
 update([done({...wxv,key:'early'},{reason:'浏览器启动失败'})])
 assert.equal(result.dataset.tone,'bad')
 assert.match(text(result),/浏览器启动失败/)
 await dismiss()
 for(const extra of [{skipped:1},{invalid:1},{groups:2},{added:3},{managerCount:9},{total:5}]){
  update([done({...one,key:JSON.stringify(extra)},{status:'数量相符',...extra})])
  assert.equal(result.dataset.tone,'warn')
  assert.doesNotMatch(text(result),/数量相符/)
  await dismiss()
 }
 update([done({...a,key:'interrupted'},{status:'已中断'})])
 assert.equal(result.dataset.tone,'stop')
 assert.match(text(result),/中断/)
 await dismiss()
 assert.ok(calls.every(op=>op==='list'),calls.join(','))
 console.log('Offline capture progress, results, repeat suppression, partial and mixed-platform batches OK')
}
run().catch(e=>{console.error(e);process.exitCode=1}).finally(()=>w.close())

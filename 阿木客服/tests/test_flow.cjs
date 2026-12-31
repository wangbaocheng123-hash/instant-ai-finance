// Exercise the real workbench with a temporary SQLite DB and in-memory clipboard.
const assert=require('node:assert/strict')
const fs=require('node:fs'),os=require('node:os'),path=require('node:path')
const {spawn}=require('node:child_process')
const {createInterface}=require('node:readline')
const {JSDOM}=require('jsdom')
const root=fs.mkdtempSync(path.join(os.tmpdir(),'amu-flow-'))
const source=path.resolve(__dirname,'../app')
fs.cpSync(source,path.join(root,'app'),{recursive:true,filter:p=>!p.includes('__pycache__')})
const proc=spawn('python',['-B','-X','utf8','app/core.py'],{cwd:root,stdio:['pipe','pipe','inherit']})
const done=new Promise(resolve=>proc.once('exit',resolve))
const page=new JSDOM(fs.readFileSync(path.join(source,'index.html'),'utf8'),{runScripts:'outside-only'})
const w=page.window,doc=w.document
const clip=[]
let deliver
w.HTMLDialogElement.prototype.showModal=function(){this.open=true}
w.HTMLDialogElement.prototype.close=function(){this.open=false}
w.HTMLElement.prototype.scrollIntoView=function(){}
createInterface({input:proc.stdout}).on('line',line=>deliver({data:JSON.parse(line)}))
w.chrome={webview:{
 addEventListener:(type,fn)=>{deliver=fn},
 postMessage:packet=>{
  assert(!['send','open','sync','latest.manual','web.start'].includes(packet.op))
  if(packet.op==='clipboard'){
   clip.push(packet.p.text)
   return deliver({data:{id:packet.id,value:true}})
  }
  proc.stdin.write(JSON.stringify(packet)+'\n')
 }
}}
const desk=w.eval(doc.querySelector('script').textContent+'\n;({call,action,refresh})')
const has=act=>doc.querySelector('#detail [data-act="'+act+'"]')
async function run(){
 const call=desk.call,act=desk.action
 await call('preview',{text:JSON.stringify([{cid:'first',text:'这是什么木头？'},{cid:'second',text:'真漂亮'}]),url:'https://www.douyin.com/video/1234567890'})
 await act('commit')
 await act('lane','todo')
 assert.equal(doc.querySelectorAll('#items .entry').length,1)
 const r=await call('detail',{id:1})
 await call('kb.put',{scope:r.scope,questions:r.body,title:'用材',category:'木材知识',enabled:true,answer:'测试材料'})
 await desk.refresh(1)
 await act('kGenerate')
 assert.equal(doc.querySelector('#draft').value,'测试材料')
 await act('kApprove')
 assert.ok(doc.querySelector('#detail [data-arg=claim]'))
 await act('logForm','claim')
 doc.querySelector('#operator').value='测试操作员'
 await act('logCommit')
 assert.deepEqual(clip,['测试材料'])
 assert.ok(!has('kGenerate')&&!has('send')&&!doc.querySelector('#draft'))
 assert.equal((await call('detail',{id:1})).phase,'回复中')
 await act('logForm','uncertain')
 await act('logCommit')
 assert.equal((await call('detail',{id:1})).phase,'待核对')
 await act('logForm','done')
 await assert.rejects(act('logCommit'),/请核实/)
 doc.querySelector('#outcome').checked=true
 doc.querySelector('#replyNote').value='隔离测试已检查'
 await act('logCommit')
 await act('lane','done')
 assert.ok(doc.querySelector('#detail').textContent.includes('隔离测试已检查'))
 assert.ok(!has('kApprove')&&!has('send')&&!doc.querySelector('[data-arg=claim]'))
 await act('kFrom')
 assert.equal(doc.querySelector('#kAnswer').value,'测试材料')
 await act('close')
 await act('lane','todo')
 assert.ok(doc.querySelector('#list').classList.contains('hide'))
 assert.equal(clip.length,1)
 await act('site','wxv')
 await act('lane','')
 assert.ok(!doc.querySelector('#latestSummary').textContent.includes('抖音'))
 assert.ok(doc.querySelector('#webBtn').classList.contains('hide'))
 await act('import')
 assert.equal(doc.querySelector('#originSite').value,'wxv')
 assert.equal(doc.querySelector('[data-arg=api]'),null)
 doc.querySelector('#raw').value=JSON.stringify([{cid:'first',text:'视频号能定制吗？'}])
 doc.querySelector('#manualItem').value='1234567890'
 await act('preview')
 await act('commit')
 await act('lane','todo')
 assert.equal(doc.querySelectorAll('#items .entry').length,1)
 assert.ok(doc.querySelector('#detail').textContent.includes('视频号能定制吗'))
 await act('site','all')
 assert.ok(has('enterSite')&&!has('locate')&&!has('kApprove')&&!doc.querySelector('#draft'))
 assert.ok(!doc.querySelector('#summary [data-act=batch]'))
 await act('enterSite')
 assert.ok(has('locate')&&!has('enterSite'))
 assert.ok(doc.querySelector('#sites [aria-pressed=true]').textContent==='视频号')
 await act('site','bili')
 assert.ok(doc.querySelector('#blank').textContent.includes('当前范围暂无评论'))
 assert.equal(doc.querySelector('#detail').textContent,'')
 await act('site','xhs')
 await act('web')
 assert.deepEqual(Array.from(doc.querySelectorAll('#sources input'),e=>e.value),['xhs'])
 await act('close')
 await act('site','dy')
 await act('lane','done')
 assert.ok(doc.querySelector('#summary').textContent.includes('人工确认 1'))
 assert.ok(doc.querySelector('#detail').textContent.includes('隔离测试已检查'))
 await act('site','all')
 await act('lane','')
 assert.equal(doc.querySelectorAll('#items .entry').length,3)
 assert.equal(clip.length,1)
 await act('demo')
 assert.equal(doc.querySelectorAll('#items .entry').length,10)
 await act('quitdemo')
 assert.equal(doc.querySelectorAll('#items .entry').length,2)
 console.log('Platform switching, unified search, platform-specific handling and receipt counts OK')
 console.log('UI workflow OK: inquiry, draft, approval, claim, uncertain, confirmed, blocked')
}
run().catch(e=>{console.error(e);process.exitCode=1}).finally(async()=>{
 proc.stdin.end()
 await done
 w.close()
 assert.equal(path.dirname(path.resolve(root)),path.resolve(os.tmpdir()))
 assert.ok(path.basename(root).startsWith('amu-flow-'))
 fs.rmSync(root,{recursive:true,force:true})
})

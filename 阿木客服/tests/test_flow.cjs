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
const clip=[],ops=[],requests=[]
let deliver, pollJobs
w.HTMLDialogElement.prototype.showModal=function(){this.open=true}
w.HTMLDialogElement.prototype.close=function(){this.open=false}
w.HTMLElement.prototype.scrollIntoView=function(){}
createInterface({input:proc.stdout}).on('line',line=>{
 // Simulate the desktop bridge's alphabetic reordering of object properties.
 const data=JSON.parse(line)
 const labels=data.value?.topicLabels
 if(labels)data.value.topicLabels=Object.fromEntries(Object.entries(labels).sort())
 deliver({data})
})
w.chrome={webview:{
 addEventListener:(type,fn)=>{deliver=fn},
 postMessage:packet=>{
  ops.push(packet.op)
  if(packet.op==='web.notes'||packet.op==='web.pick'){
   requests.push(packet)
   const choose=packet.p.mode==='choose'
   const wxv=packet.p.platform==='wxv'||packet.p.key==='wxv-session'
   const sample={creator:true,item:wxv?'wxv:creator':'xhs:creator',key:wxv?'wxv-session':'session',title:'',main:0,replies:0,finished:!choose,
    status:choose?(wxv?'请选择作品':'请选择笔记'):'需核对',reason:choose?'请选择':'请在扩展管理页重新加载后再试。',
    notes:choose?[{...(wxv?{source:'recent',commentCount:0}:{}),slot:wxv?'slotB':'slotA',title:wxv?'视频 <模拟>':'榫卯 <演示>',published:'2026-12-30 12:20'}]:[]}
   // Keep another platform busy to verify platform-specific rendering, picks and scope.
   const other={...sample,item:'xhs:creator',key:'second',status:'请选择笔记',title:'另一平台正在获取',
    notes:[{slot:'slotA',title:'跨平台笔记'}],finished:false}
   pollJobs=wxv?[other,sample]:[sample]
   return deliver({data:{id:packet.id,value:pollJobs}})
  }
  if(packet.op==='web.poll'&&pollJobs){
   return deliver({data:{id:packet.id,value:pollJobs}})
  }
  if(packet.op==='web.start'&&packet.p.selected.length===1&&packet.p.selected[0]==='wxv'){
   requests.push(packet)
   return deliver({data:{id:packet.id,value:[]}})
  }
  if(packet.op==='kb.folder')return deliver({data:{id:packet.id,value:'fixture'}})
  if(packet.op.startsWith('daily.'))return deliver({data:{id:packet.id,value:{available:false,pending:false}}})
  assert(!['send','open','sync','latest.manual','web.start','check','upgrade'].includes(packet.op))
  if(packet.op==='clipboard'){
   clip.push(packet.p.text)
   return deliver({data:{id:packet.id,value:true}})
  }
  proc.stdin.write(JSON.stringify(packet)+'\n')
 }
}}
const desk=w.eval(doc.querySelector('script').textContent+'\n;({call,action,refresh,setUpdateInfo,webPoll,changeScope,workText,visibleVid})')
const has=act=>doc.querySelector('#detail [data-act="'+act+'"]')
async function run(){
 const call=desk.call,act=desk.action
 await call('preview',{text:JSON.stringify([{cid:'first',text:'这是什么木头？'},{cid:'second',text:'真漂亮'}]),url:'https://www.douyin.com/video/1234567890'})
 await act('commit')
 assert.ok(doc.querySelector('#captureResult').open)
 assert.match(doc.querySelector('#captureResult').textContent,/评论导入完成/)
 assert.doesNotMatch(doc.querySelector('#captureResult').textContent,/数量相符/)
 await act('captureDismiss')
 await act('lane','todo')
 assert.equal(doc.querySelectorAll('#items .entry').length,1)
 const selectTopic=t=>doc.querySelector('#topics [data-arg="'+t+'"]')
 assert.equal(selectTopic('wood').textContent,'木材咨询1')
 assert.equal(doc.querySelectorAll('#items .badge,#items .workLine').length,0)
 await act('filterTopic','wood')
 assert.equal(selectTopic('wood').getAttribute('aria-pressed'),'true')
 await act('topicForm')
 doc.querySelector('#topicChoice').value='tech'
 await act('setTopic')
 assert.equal(doc.querySelectorAll('#items .entry').length,0)
 assert.equal(selectTopic('tech').textContent,'技术咨询1')
 await act('filterTopic','tech')
 await act('topicForm')
 doc.querySelector('#topicChoice').value=''
 await act('setTopic')
 await act('filterTopic','')
 assert.equal(selectTopic('wood').textContent,'木材咨询1')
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
 assert.equal(doc.querySelector('#items .entry.is-author,#detail .line.is-author'),null)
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
 assert.ok(!doc.querySelector('#webBtn').classList.contains('hide'))
 for(const site of ['wxv','bili','xhs','all']){
  await act('site',site)
  await act('web')
  const checked=Array.from(doc.querySelectorAll('#sources input:checked'),c=>c.value)
  if(site==='xhs'||site==='wxv'){
   assert.ok(doc.querySelector('#notePanel [data-act=noteLatest]'))
   if(site==='wxv'){
    assert.equal(doc.querySelector('#latestActions [data-act=noteLatest]').textContent,'获取最新作品评论')
    assert.equal(doc.querySelector('#notePanel [data-act=noteList]').textContent,'选择其他作品')
    assert.equal(doc.querySelector('#noteLinks [data-act=noteBuiltin]'),null)
    assert.match(doc.querySelector('#notePanel').textContent,/视频号助手/)
    assert.doesNotMatch(doc.querySelector('#dc').textContent,/小红书|笔记/)
   }else assert.ok(doc.querySelector('#noteLinks [data-act=noteBuiltin]'))
   assert.equal(doc.querySelector('#noteLinks').open,false)
   assert.deepEqual(Array.from(doc.querySelectorAll('#engine option'),e=>e.value),['chrome','edge'])
  }else{
   assert.deepEqual(checked,site==='all'?['dy','xhs','wxv','bili']:[site])
   assert.equal(doc.querySelector('#engine option[value=builtin]').disabled,true)
  }
  assert.ok(doc.querySelector('[data-act=webTabs]'))
  if(site==='all'){
   for(const el of doc.querySelectorAll('#sources input'))if(['bili','wxv'].includes(el.value))el.click()
   assert.equal(doc.querySelector('#engine option[value=builtin]').disabled,false)
  }
  await act('close')
 }
 assert.ok(!ops.some(op=>['web.start','web.tabs','latest.manual'].includes(op)))
 await act('site','wxv')
 await act('import')
 assert.equal(doc.querySelector('#originSite').value,'wxv')
 assert.equal(doc.querySelector('[data-arg=api]'),null)
 doc.querySelector('#raw').value=JSON.stringify([{cid:'first',text:'视频号能定制吗？'}])
 doc.querySelector('#manualItem').value='https://channels.weixin.qq.com/web/pages/feed?objectId=1234567890&tracking=ignore'
 await act('preview')
 await act('commit')
 await act('lane','todo')
 assert.equal(doc.querySelectorAll('#items .entry').length,1)
 assert.ok(doc.querySelector('#detail').textContent.includes('视频号能定制吗'))
 assert.ok(doc.querySelector('#latestActions [data-act=noteLatest]'))
 await act('webCurrent')
 assert.equal(doc.querySelector('#webLinks').value,'https://channels.weixin.qq.com/web/pages/feed?objectId=1234567890')
 await act('close')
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
 assert.equal(requests.length,0)
 assert.equal(doc.querySelector('#webLinks').value,'')
 await act('close')
 await act('noteLatest')
 assert.equal(requests.at(-1).op,'web.notes')
 assert.equal(requests.at(-1).p.mode,'latest')
 assert.equal(requests.at(-1).p.platform,'xhs')
 assert.ok(!requests.at(-1).p.text&&!doc.querySelector('#noteLinks').open)
 assert.ok(doc.querySelector('#webJobs').textContent.includes('重新加载'))
 assert.ok(doc.querySelector('#captureResult').open)
 assert.match(doc.querySelector('#captureBody').textContent,/重新加载/)
 await act('captureDismiss')
 assert.ok(doc.querySelector('#dlg').open&&doc.querySelector('#notePanel'))
 assert.ok(!doc.querySelector('#webJobs').textContent.includes('1 到 30'))
 await act('noteList')
 assert.equal(requests.at(-1).p.mode,'choose')
 const pick=doc.querySelector('.noteOptions button')
 assert.ok(pick.textContent.includes('榫卯 <演示>'))
 assert.equal(pick.dataset.arg,'slotA')
 await act('notePick',pick.dataset.arg)
 assert.equal(requests.at(-1).op,'web.pick')
 assert.equal(requests.at(-1).p.key,'session')
 await act('close')
 const num=requests.length
 await act('site','wxv')
 await act('web')
 assert.equal(requests.length,num)
 const engine=doc.querySelector('#engine')
 engine.value='edge'
 engine.onchange()
 await act('noteLatest')
 assert.equal(requests.at(-1).p.platform,'wxv')
 assert.equal(requests.at(-1).p.engine,'edge')
 assert.equal(requests.at(-1).p.mode,'latest')
 assert.equal(doc.querySelector('#noteLinks').open,false)
 assert.equal(doc.querySelector('#notePanel [data-act=noteLatest]').disabled,false)
 assert.doesNotMatch(doc.querySelector('#webJobs').textContent,/跨平台|另一平台/)
 // Diagnostics must stay scoped to this job, visible across progress updates,
 // and copy only explicit numeric counts after the user's click.
 const diagnostic=()=>doc.querySelector('#webJobs details[data-wxv]')
 assert.equal(diagnostic(),null)
 pollJobs=[pollJobs[0],{...pollJobs[1],title:'模拟标题',finished:false,status:'等待列表',reason:'请在本页点击最近视频',
  diagStep:'management',diag:{recent:1,articles:'2',dates:4,cards:0,frames:-1,openRoots:true,unreadable:3.5,url:'模拟私有链接'}}]
 await desk.webPoll()
 assert.ok(diagnostic())
 diagnostic().open=true
 pollJobs=[pollJobs[0],{...pollJobs[1],finished:true,status:'需核对',reason:'未找到作品管理入口',diagStep:'frameUnavailable'}]
 await desk.webPoll()
 assert.ok(diagnostic().open)
 assert.match(doc.querySelector('#webJobs').textContent,/未找到作品管理入口/)
 assert.doesNotMatch(diagnostic().textContent,/模拟|图文标签|开放组件|可见内嵌页|不可读内嵌页/)
 assert.equal(clip.length,1)
 await act('wxvDiag',diagnostic().querySelector('button').dataset.arg)
 assert.equal(clip[1],'视频号 · 内嵌页不可读　列表诊断　视频标签 1　日期 4　识别作品 0')
 const managerDiag={managerCards:5,matchedCards:1,headers:1,ids:0,commentRows:4,managerCount:5,item:123,title:'模拟标题',url:'链接'}
 pollJobs=[pollJobs[0],{...pollJobs[1],diag:managerDiag,diagStep:'managerId'}]
 await desk.webPoll()
 assert.ok(diagnostic().open)
 await act('wxvDiag',diagnostic().querySelector('button').dataset.arg)
 assert.equal(clip[2],'视频号 · 管理页核对编号　评论诊断　管理页作品 5　匹配作品 1　详情标题 1　编号个数 0　评论行 4　管理页计数 5')
 for(const [diagStep,label] of [['managerMatch','核对左侧作品'],['managerOpening','等待右侧评论区'],
                               ['managerAmbiguous','核对目标视频'],['managerManual','手动选中视频']]){
  pollJobs=[pollJobs[0],{...pollJobs[1],diagStep,finished:false,status:'等待选中作品',
   reason:'请在左侧点击《模拟标题 <img>》的标题。',diag:{selectionClicks:1,emptyPanel:1,account:42,body:'私有内容'}}]
  await desk.webPoll()
  assert.ok(diagnostic().open)
  assert.match(doc.querySelector('#webJobs').textContent,/模拟标题 <img>/)
  assert.equal(doc.querySelector('#webJobs img'),null)
  await act('wxvDiag',diagnostic().querySelector('button').dataset.arg)
  assert.equal(clip.at(-1),'视频号 · '+label+'　评论诊断　自动点击次数 1　右栏空白 1')
 }
 const localVid='wxv:local-'+'ab'.repeat(32)
 const localDiag={accountFound:1,accountMatch:0,coverMatch:1,relatedMatches:300,
   account:'模拟账号',ownerKey:localVid,cover:'https://example.org/private',title:'模拟标题'}
 for(const [diagStep,label] of [['managerAccount','核对账号'],['managerEvidence','核对跨页作品'],['managerLocal','核对本地作品']]){
  pollJobs=[pollJobs[0],{...pollJobs[1],diagStep,diag:localDiag}]
  await desk.webPoll()
  assert.ok(diagnostic().open)
  await act('wxvDiag',diagnostic().querySelector('button').dataset.arg)
  assert.equal(clip.at(-1),'视频号 · '+label+'　评论诊断　首页识别账号 1　管理页账号匹配 0　封面匹配 1　其他匹配作品 300')
 }
 pollJobs=[pollJobs[0],{...pollJobs[1],finished:true,status:'需核对',
   diag:{matchedCards:0,selectionClicks:3,emptyPanel:true,accountFound:'1',accountMatch:2,coverMatch:-1,relatedMatches:301}}]
 await desk.webPoll()
 assert.doesNotMatch(diagnostic().textContent,/自动点击次数|右栏空白|账号|封面匹配|其他匹配作品/)
 await act('noteList')
 assert.equal(diagnostic(),null)
 await assert.rejects(act('wxvDiag','wxv-session'),/任务已变化/)
 assert.equal(requests.at(-1).p.platform,'wxv')
 assert.equal(requests.at(-1).p.mode,'choose')
 assert.match(doc.querySelector('#webBar').textContent,/等待选择作品/)
 assert.equal(doc.querySelector('#notePanel [data-act=noteLatest]').disabled,true)
 const card=doc.querySelector('.noteOptions button')
 assert.equal(card.dataset.arg,'slotB')
 assert.match(card.textContent,/视频 <模拟>/)
 assert.match(card.textContent,/最近视频 · 卡片参考 0 条评论/)
 await assert.rejects(act('notePick','slotA'),/作品列表已变化/)
 await act('notePick',card.dataset.arg)
 assert.equal(requests.at(-1).p.key,'wxv-session')
 assert.equal(requests.at(-1).p.slot,'slotB')
 await act('close')
 await desk.changeScope('wxv','all')
 await act('noteList')
 pollJobs=[pollJobs[0],{...pollJobs[1],bound:true,notes:[],item:'wxv:1234567890',title:'视频作品',status:'核对数量'}]
 await desk.webPoll()
 assert.equal(doc.querySelector('#video').value,'current')
 assert.equal(doc.querySelector('#sites [aria-pressed=true]').dataset.arg,'wxv')
 assert.doesNotMatch(doc.querySelector('#webJobs').textContent,/跨平台|另一平台/)
 pollJobs=[pollJobs[0],{...pollJobs[1],source:'recent',commentCount:4,managerCount:5,status:'需核对',
  finished:true,reason:'数量不一致',diag:managerDiag,diagStep:'commentRows'}]
 await desk.webPoll()
 assert.match(doc.querySelector('#webJobs').textContent,/卡片参考 4 条评论 · 评论管理 5 条/)
 assert.match(diagnostic().textContent,/读取评论内容/)
 assert.doesNotMatch(diagnostic().textContent,/模拟|链接|123/)
 assert.doesNotMatch(doc.querySelector('#webJobs').textContent,/本地识别/)
 pollJobs=[pollJobs[0],{...pollJobs[1],localIdentity:true,item:localVid,title:'本地作品 <样例>',finished:false,status:'正在读取',diag:localDiag,diagStep:'managerLocal'}]
 await desk.webPoll()
 const identity='本地识别 · 已核对账号、标题和发布时间'
 assert.ok(doc.querySelector('#webJobs').textContent.includes(identity))
 assert.ok(doc.querySelector('#latestSummary').textContent.includes(identity))
 assert.match(doc.querySelector('#webJobs').textContent,/本地作品 <样例>/)
 assert.doesNotMatch(doc.querySelector('#webJobs').textContent,/local-|模拟账号|example\.org/)
 pollJobs=[pollJobs[0],{...pollJobs[1],finished:true,status:'需核对'}]
 await desk.webPoll()
 await act('wxvDiag',diagnostic().querySelector('button').dataset.arg)
 assert.doesNotMatch(clip.at(-1),/local-|样例|模拟账号|example\.org/)
 assert.equal(desk.workText({title:'测试',vid:localVid,account:'视频号网页'}),'测试 · 本地识别 · 视频号网页')
 for(const id of [localVid+'a','wxv:12345','wxv:local-note','dy:local-'+'ab'.repeat(32)])assert.equal(desk.visibleVid(id),id)
 pollJobs=[pollJobs[0],{...pollJobs[1],title:''}]
 await desk.webPoll()
 assert.doesNotMatch(doc.querySelector('#webJobs').textContent,/local-/)
 pollJobs=[]
 await desk.webPoll()
 await act('close')
 await act('web')
 await assert.rejects(act('webStart'),/获取最新作品评论/)
 const url='https://channels.weixin.qq.com/web/pages/feed?objectId=1234567890'
 await act('webAdd',url)
 assert.equal(doc.querySelector('#noteLinks').open,true)
 await act('webStart')
 assert.equal(requests.at(-1).op,'web.start')
 assert.equal(requests.at(-1).p.text,url)
 assert.deepEqual([...requests.at(-1).p.selected],['wxv'])
 await act('noteCurrent',url)
 assert.equal(requests.at(-1).p.text,url)
 assert.deepEqual([...requests.at(-1).p.selected],['wxv'])
 await act('close')
 console.log('Creator work selection, platform isolation, progress and optional links OK')
 await act('site','dy')
 await act('lane','done')
 assert.ok(doc.querySelector('#summary').textContent.includes('人工确认 1'))
 assert.ok(doc.querySelector('#detail').textContent.includes('隔离测试已检查'))
 await act('site','all')
 await act('lane','')
 assert.equal(doc.querySelectorAll('#items .entry').length,3)
 assert.equal(clip.length,11) // one draft and ten explicitly copied diagnostics
 const currentSection=()=>doc.querySelector('#menu [aria-pressed=true]').dataset.arg
 const selectedSite=()=>doc.querySelector('#sites [aria-pressed=true]').dataset.arg
 assert.equal(currentSection(),'comments')
 assert.equal(doc.querySelector('#updateHint').hidden,true)
 await act('section','comments')
 assert.equal(doc.querySelector('#commentItems').hidden,true)
 await act('section','comments')
 assert.equal(doc.querySelector('#commentItems').hidden,false)
 assert.equal(doc.querySelector('#commentItems button:last-child .caption').textContent,'作者回复')
 await act('section','book')
 await act(doc.querySelector('#bookFolder').dataset.act)
 assert.equal(ops.filter(x=>x==='kb.folder').length,1)
 assert.equal(currentSection(),'book')
 assert.equal(selectedSite(),'all')
 assert.ok(doc.querySelector('#bookRows').textContent.includes('测试材料'))
 await act('site','wxv')
 assert.equal(currentSection(),'book')
 assert.ok(!doc.querySelector('#bookRows').textContent.includes('测试材料'))
 await act('site','dy')
 assert.ok(doc.querySelector('#bookRows').textContent.includes('测试材料'))
 await act('section','publish')
 assert.equal(selectedSite(),'dy')
 for(const site of ['bili','xhs','wxv','all']){
  await act('site',site)
  assert.equal(currentSection(),'publish')
  assert.equal(selectedSite(),site)
  assert.equal(doc.querySelector('#publishPane button'),null)
 }
 await act('section','comments')
 assert.equal(currentSection(),'comments')
 assert.equal(selectedSite(),'all')
 assert.equal(doc.querySelector('#commentItems').hidden,false)
 assert.equal(ops.filter(op=>op==='daily.check').length,1)
 const hint=doc.getElementById('updateHint')
 desk.setUpdateInfo({available:true,version:'9.0.0',sha:'a'.repeat(40),message:'模拟新版'})
 assert.ok(!hint.hidden&&hint.textContent.includes('9.0.0'))
 await act('updateHint')
 assert.equal(doc.querySelector('#upgrade [data-act=upgrade]').dataset.arg,'a'.repeat(40))
 await act('close')
 assert.equal(hint.hidden,false)
 desk.setUpdateInfo({available:false})
 assert.equal(hint.hidden,true)
 assert.ok(!ops.includes('upgrade'))
 await act('demo')
 assert.equal(doc.querySelectorAll('#items .entry').length,10)
 await act('quitdemo')
 assert.equal(doc.querySelectorAll('#items .entry').length,2)
 assert.equal(ops.filter(op=>op==='latest.startup').length,1)
 await act('latestOptions')
 doc.querySelector('#latestOwner').value='fixture.owner'
 doc.querySelector('#latestAuto').checked=true
 await act('latestSave')
 const status=await call('latest.status')
 assert.equal(status.jobs.length,0)
 assert.equal(status.recent.length,0)
 assert.ok(status.dueAt&&doc.querySelector('#latestSummary').textContent.includes(status.dueAt))
 await act('latestOptions')
 assert.ok(doc.querySelector('#dc').textContent.includes('24 小时'))
 doc.querySelector('#latestAuto').checked=false
 await act('latestSave')
 assert.ok(doc.querySelector('#latestSummary').textContent.includes('自动获取已关闭'))
 assert.equal(ops.filter(op=>op==='latest.startup').length,1)
 assert.ok(!ops.includes('web.setup')&&!ops.includes('web.tabs'))
 await call('preview',{platform:'dy',item:'1234567891',title:'界面合成作品',
  text:JSON.stringify([{cid:'a',text:'这是什么木？'},{cid:'b',text:'斧柄打入楔子会不会裂开？'},{cid:'c',text:'请问这是什么木头？'}])})
 await act('commit')
 await act('lane','todo')
 assert.equal(doc.querySelectorAll('#items .topicGroup').length,2)
 assert.deepEqual([...doc.querySelectorAll('#topics [data-arg]')].map(b=>b.dataset.arg),['','wood','tech'])
 assert.equal(doc.querySelector('#commentItems .grouplabel').textContent,'智能分类')
 assert.equal(doc.querySelectorAll('#commentItems [data-act=category]').length,10)
 assert.ok(!doc.querySelector('#items').textContent.includes('界面合成作品'))
 assert.equal(doc.querySelectorAll('#items .entry .badge').length,0)
 await act('filterTopic','tech')
 assert.equal(doc.querySelectorAll('#items .entry').length,1)
 assert.ok(doc.querySelector('#items').textContent.includes('楔子'))
 doc.querySelector('#draft').value='待确认的结构问题'
 await act('filterTopic','wood')
 assert.equal(doc.querySelectorAll('#items .entry').length,2)
 await act('filterTopic','tech')
 assert.equal(doc.querySelector('#draft').value,'待确认的结构问题')
 await act('site','all')
 assert.equal(selectTopic('').getAttribute('aria-pressed'),'true')
 assert.ok(doc.querySelector('#items').textContent.includes('界面合成作品'))
 await call('preview',{platform:'bili',url:'https://www.bilibili.com/video/BV1xx411c7mD',title:'合成视频',
  text:JSON.stringify([
   {cid:'101',uid:'101',name:'观众',text:'这是什么木料？'},
   {cid:'102',parent:'101',uid:'102',name:'同名用户',text:'测试 <原文>',mine:true},
   {cid:'103',parent:'101',uid:'103',name:'同名用户',text:'我也想知道'},
   {cid:'104',uid:'102',name:'同名用户',text:'作品补充说明',mine:true}
  ])})
 await act('commit')
 assert.equal(selectedSite(),'bili')
 const entries=()=>[...doc.querySelectorAll('#items .entry')]
 assert.equal(entries().length,4)
 const question=entries().find(e=>e.textContent.includes('这是什么木料'))
 assert.ok(question.nextElementSibling.matches('.entry.is-author.author-reply'))
 assert.match(question.nextElementSibling.textContent,/测试 <原文>/)
 assert.equal(question.nextElementSibling.getAttribute('aria-describedby'),question.id)
 assert.equal(entries().filter(e=>e.matches('.author-reply')).length,1)
 assert.match(question.textContent,/同楼有 UP 主回复 · 待核对/)
 assert.equal(question.classList.contains('is-author'),false)
 assert.equal(entries().find(e=>e.textContent.includes('我也想知道')).classList.contains('is-author'),false)
 await act('pick',question.dataset.arg)
 assert.match(doc.querySelector('.replyInfo').textContent,/核实回复对象/)
 const ownerReply=doc.querySelector('#detail details[open] [data-act=jump] b.sent')
 assert.equal(ownerReply.textContent,'UP 主')
 assert.ok(ownerReply.closest('[data-act=jump].is-author'))
 assert.equal(doc.querySelectorAll('#detail details[open] [data-act=jump].is-author').length,1)
 assert.match(ownerReply.parentElement.textContent,/测试 <原文>/)
 assert.equal(doc.querySelectorAll('#detail details[open] b.sent').length,1)
 assert.equal(doc.querySelector('#draft'),null)
 await act('category','8')
 assert.equal(entries().length,2)
 assert.ok(entries().every(e=>e.textContent.includes('UP 主本人')))
 assert.ok(entries().every(e=>!e.matches('.author-reply')&&!e.hasAttribute('aria-describedby')))
 assert.match(doc.querySelector('#summary').textContent,/评论和楼中楼回复/)
 assert.doesNotMatch(doc.querySelector('#items').textContent,/我也想知道/)
 for(const row of entries()){
  await act('pick',row.dataset.arg)
  assert.ok(row.matches('.is-author.chosen'))
  assert.ok(doc.querySelector('#detail .line.is-author .nickname'))
  assert.ok(doc.querySelector('#detail .line.is-author .commentText'))
  const sameUser=[...doc.querySelectorAll('#detail details')].find(el=>el.querySelector('summary').textContent==='同一用户的其他评论')
  assert.ok(sameUser.querySelector('[data-act=jump].is-author .avatar'))
  assert.match(sameUser.querySelector('[data-act=jump].is-author').textContent,/同名用户/)
  assert.match(doc.querySelector('#detail').textContent,row.textContent.includes('原文')?/本人的楼中楼回复/:/本人的评论/)
  assert.equal(has('logForm'),null)
  assert.equal(doc.querySelector('#draft'),null)
 }
 await act('lane','done')
 assert.equal(entries().length,0)
 // Exercise the same selectors used by all three sections. These switches must not
 // start an assistant task or expose a browser adapter for a manual platform.
 const beforeRegions=ops.length
 const region=()=>doc.querySelector('#regions [aria-pressed=true]')?.dataset.arg
 const memberIds=()=>Array.from(doc.querySelectorAll('#regionSites button'),b=>b.dataset.arg)
 const domestic=['dy','xhs','wxv','bili','weibo','baijia','penguin','wechat','sohu','toutiao']
 const overseas=['tiktok','youtube','facebook','instagram']
 assert.equal(region(),'cn')
 assert.deepEqual(memberIds(),domestic)
 await act('site','wechat')
 await act('region','global')
 assert.equal(region(),'global')
 assert.equal(selectedSite(),'tiktok')
 assert.deepEqual(memberIds(),overseas)
 await act('site','youtube')
 await act('section','book')
 assert.equal(selectedSite(),'youtube')
 await act('region','cn')
 assert.equal(selectedSite(),'wechat')
 assert.equal(currentSection(),'book')
 await act('section','publish')
 await act('region','global')
 assert.equal(currentSection(),'publish')
 assert.match(doc.querySelector('#publishScope').textContent,/国外.*YouTube/)
 assert.equal(doc.querySelector('#publishPane button'),null)
 await act('section','comments')
 await act('category','')
 assert.ok(doc.querySelector('#webBtn').classList.contains('hide'))
 assert.equal(doc.querySelector('#latestActions button'),null)
 await act('import')
 const sourceSite=doc.querySelector('#originSite')
 assert.equal(sourceSite.value,'youtube')
 assert.deepEqual(Array.from(sourceSite.querySelectorAll('optgroup'),g=>[g.label,g.children.length]),[['国内',10],['国外',4]])
 assert.ok(doc.querySelector('#url').disabled)
 assert.equal(doc.querySelector('[data-arg=api]'),null)
 doc.querySelector('#raw').value='木友：能定制鲁班凳吗？'
 doc.querySelector('#manualItem').value='fixture-01'
 await act('preview')
 await act('commit')
 assert.equal(selectedSite(),'youtube')
 assert.equal(entries().length,1)
 assert.match(doc.querySelector('#detail').textContent,/能定制鲁班凳吗/)
 await act('site','all')
 assert.equal(region(),undefined)
 const ytRow=entries().find(e=>e.textContent.includes('YouTube'))
 assert.ok(ytRow)
 await act('pick',ytRow.dataset.arg)
 await act('enterSite')
 assert.equal(region(),'global')
 assert.equal(selectedSite(),'youtube')
 assert.ok(!ops.slice(beforeRegions).some(op=>/^(web\.(start|tabs|notes|pick|setup)|latest\.manual|sync|send|publish)$/.test(op)))
 // Real import and detail flow. Same name, same text and a shared thread
 // must not transfer the author's style to a viewer on any platform.
 const authorSites=[...domestic,...overseas]
 const samples=authorSites.flatMap(platform=>{
  const shared={platform,vid:'sample-post',account:'示例作者',name:'示例作者',text:platform+' 提到示例作者'}
  return [{...shared,cid:'q',uid:'viewer'},{...shared,cid:'a',uid:'creator',parent:'q',mine:true}]
 })
 await call('preview',{text:JSON.stringify(samples)})
 await act('commit')
 assert.equal(selectedSite(),'all')
 const sampleRows=entries().filter(el=>el.querySelector('.msg').textContent.endsWith(' 提到示例作者'))
 assert.equal(sampleRows.length,28)
 for(const site of authorSites){
  const pair=sampleRows.filter(row=>row.querySelector('.msg').textContent===site+' 提到示例作者')
  assert.equal(pair.length,2,site)
  assert.equal(pair.filter(row=>row.matches('.is-author')).length,1,site)
  assert.ok(pair[0].nextElementSibling===pair[1]&&pair[1].matches('.author-reply.is-author'),site)
  assert.equal(pair[1].getAttribute('aria-describedby'),pair[0].id,site)
  for(const row of pair){
   const item=await call('detail',{id:+row.dataset.arg})
   assert.equal(item.platform,site)
   assert.equal(row.matches('.is-author'),item.cid==='a',site)
   if(item.cid==='a')assert.ok(row.querySelector('.avatar')&&row.querySelector('.nickname'))
  }
 }
 await desk.changeScope('wxv','all',0,false)
 const viewer=entries().find(e=>!e.matches('.is-author')&&e.textContent.includes('wxv 提到示例作者'))
 await act('pick',viewer.dataset.arg)
 assert.equal(doc.querySelector('#detail .line.is-author'),null)
 const authorLink=doc.querySelector('#detail [data-act=jump].is-author')
 assert.ok(authorLink.querySelector('.avatar'))
 assert.match(authorLink.textContent,/wxv 提到示例作者/)
 await act('jump',authorLink.dataset.arg)
 assert.ok(doc.querySelector('#items .entry.chosen.is-author .avatar'))
 assert.ok(doc.querySelector('#detail .line.is-author .avatar'))
 assert.equal(doc.querySelector('#detail [data-act=jump]').classList.contains('is-author'),false)
 assert.equal(doc.querySelector('#draft'),null)
 await act('locate')
 assert.match(doc.querySelector('#dc .is-author').textContent,/wxv 提到示例作者/)
 await act('close')
 // The last question and its two replies move to page two together.
 const boundary=Array.from({length:60},(_,i)=>({cid:String(210+i),text:'模拟咨询 '+i,likes:100-i}))
 boundary.push({cid:'310',parent:'269',text:'模拟答复一',mine:true},{cid:'311',parent:'269',text:'模拟答复二',mine:true})
 await call('preview',{platform:'bili',url:'https://www.bilibili.com/video/BV1xx411c7mE',title:'模拟翻页',text:JSON.stringify(boundary)})
 await act('commit')
 doc.querySelector('#order').value='likes'
 await desk.refresh()
 assert.equal(entries().length,59)
 assert.match(doc.querySelector('#pager').textContent,/第 1–59 条.*下一页/)
 const beforePage=entries().map(e=>e.id)
 await act('next')
 assert.equal(entries().length,3)
 assert.match(doc.querySelector('#pager').textContent,/第 60–62 条.*上一页/)
 assert.match(entries()[0].textContent,/模拟咨询 59/)
 assert.ok(entries().slice(1).every(e=>e.matches('.author-reply')&&e.getAttribute('aria-describedby')===entries()[0].id))
 await act('prev')
 assert.deepEqual(entries().map(e=>e.id),beforePage)
 console.log('Author styling and grouped replies across 14 platforms, pagination, thread, same user and location dialog OK')
 console.log('Region switching, manual import and cross-region handling OK')
 console.log('Bilibili creator comments, thread hints, separate author filter and reply lock OK')
 console.log('Grouped inquiries, corrections, topic switching, draft and title visibility OK')
 console.log('Startup once, next opening time and manual-only mode OK')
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

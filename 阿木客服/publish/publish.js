
// Independent publishing state. No platform action is sent when switching tabs or saving.
const publisher=(()=>{
 const pane=$('publishPane')
 // Use the shared platform catalogue. The region filters the checkboxes, never
 // the saved multi-selection or the current comment and knowledge scope.
 let labels={},keys=[],group=''
 const visibleKeys=()=>group==='all'?keys:regionMembers(group).map(s=>s.id)
 const hasPortal=k=>data?.portals?.includes(k)===true
 const accessLabel=k=>hasPortal(k)?'可打开后台':'自行打开后台'
 const accountLabel=k=>{
  const name=item&&profile(k).account
  return name?accessLabel(k)+' · '+name:accessLabel(k)
 }
 function syncRegion(){
  labels=Object.fromEntries(list.platforms.map(s=>[s.id,s.label]))
  keys=Object.keys(labels)
  group=regionOf(platform)||(platform==='all'?'all':list.platforms[0].region)
  if(data&&tab==='edit')redrawPlatformBar()
 }
 const status={ready:'待后台操作',unknown:'结果待核对',review:'平台审核中',done:'已发布 · 人工确认',cancelled:'已取消'}
 const ext={video:/\.(mp4|mov|m4v|webm)$/i,cover:/\.(jpg|jpeg|png|webp)$/i}
 const pendingAccount='当前登录账号（待核对）',frameLabel='到抖音后台选封面'
 const sizeText=bytes=>bytes>=1e9?(bytes/1e9).toFixed(2)+' GB':bytes>=1e6?(bytes/1e6).toFixed(1)+' MB':Math.ceil(bytes/1024)+' KB'
 const multiple=w=>!w.splitFile&&w.files.filter(f=>ext.video.test(f.name)).length>1
 const svg={dy:'M14 3v13a4.5 4.5 0 1 1-5-4.5M14 3q1 6 7 6',bili:'M3 8q0-2 2-2h14q2 0 2 2v11H3zM8 11v3m8-3v3M8 2l4 4 4-4',wxv:'M12 12C4 3-2 12 5 16s15-6 10-11-10 6-3 12 13-5 7-6Q16 10 12 12'}
 const symbol=k=>`<span class="pIcon ${esc(k)}" aria-hidden="true">${k==='xhs'?'小红书':svg[k]?'<svg class="i" viewBox="0 0 24 24"><path d="'+svg[k]+'"/></svg>':esc(labels[k].slice(0,1))}</span>`
 const b=(a,t,k='',c='')=>`<button type="button" data-pub="${a}" data-key="${esc(k)}" class="${c}">${t}</button>`
 const opt=(v,t,s)=>`<option value="${esc(v)}" ${s===v?'selected':''}>${esc(t)}</option>`
 const tagText=tags=>tags.map(t=>'#'+t).join(' ')
 const fullBody=d=>[d.body,tagText(d.tags)].filter(Boolean).join('\n\n')
 const api=(op,p={})=>call('publish.'+op,p)
 const pop=(title,body,footer='')=>modal(title,'<div class="pModal">'+body+(footer?'<div class="row back pFoot">'+btn('close','返回')+footer+'</div>':'')+'</div>')
 const selected=()=>item?item.draft.selected:pending
 const profile=k=>k==='common'?item.draft.common:item.draft.platforms[k]
 const merged=k=>({...item.draft.common,...profile(k)})
 const folders=()=>data?.works||[]
 const jobs=()=>data?.jobs||[]
 const changed=k=>['title','body','tags'].some(f=>Object.hasOwn(profile(k),f))
 const textKey=x=>x.normalize('NFKC').trim().toLowerCase()
 let item=null,data=null,tab='edit',editor='common',site='',pending=[],engine='default',timer=null,dirty=false,saving=null,busy=false,loading=null,epoch=0,jobFilter='',search=''
 let confirmed=null,watchId=0
 function saveLabel(s){if($('pSaveState'))$('pSaveState').textContent=s}
 function mark(){
  dirty=true;saveLabel('有未保存的修改');clearTimeout(timer)
  timer=setTimeout(()=>flushDraft().catch(e=>toast(e.message)),450)
 }
 async function flushDraft(){
  clearTimeout(timer)
  if(saving)await saving
  if(!item||!dirty||list.demo)return
  const old=item
  dirty=false;saveLabel('正在保存…')
  saving=api('save',{id:old.id,rev:old.rev,draft:old.draft}).then(x=>{
   old.rev=x.rev
   for(const k of keys){const a=old.draft.platforms[k].account.trim();if(a&&a!==pendingAccount)data.defaults[k]=a}
   saveLabel(dirty?'有未保存的修改':'草稿已保存')
  }).catch(err=>{dirty=true;saveLabel('保存失败，请重试');throw err}).finally(()=>saving=null)
  await saving
  if(dirty)await flushDraft()
 }
 function setData(newData,id=item?.id){
  data=newData;item=folders().find(w=>w.id===id)||folders()[0]||null
  if(item&&!selected().includes(site))site=selected()[0]||''
  if(editor!=='common'&&!selected().includes(editor))editor='common'
 }
 async function enter(){
  if(!group)syncRegion()
  if(list.demo){resetState();pane.innerHTML='<div class="pBlank"><h2>体验示例中暂停视频发布</h2><p>退出示例后可导入本机作品和记录发布结果。</p></div>';document.querySelectorAll('#publishHead button').forEach(x=>x.disabled=true);return}
  document.querySelectorAll('#publishHead button').forEach(x=>x.disabled=false)
  if(data)return
  if(loading)return loading
  const key=epoch
  pane.innerHTML='<div class="pBlank">正在读取本机作品库…</div>'
  loading=api('load').then(r=>{if(epoch===key){setData(r);draw()}}).catch(e=>{
   pane.innerHTML='<div class="pBlank"><p>'+esc(e.message)+'</p>'+b('reload','重新载入')+'</div>'
  }).finally(()=>loading=null)
  return loading
 }
 function resetState(){
  ++epoch;clearTimeout(timer);data=item=confirmed=null;dirty=false;tab='edit';pending=[];site='';editor='common';search=jobFilter=group=''
  pane.innerHTML='';$('pJobTab').textContent='任务记录'
 }
 function switchItem(id,keep=false){
  item=folders().find(w=>w.id===id)||null
  if(!keep){site=selected()[0]||'';editor='common'}
  tab='edit';draw();pane.scrollTop=0
 }
 function match(k,type){
  const manual=profile(k)[type],files=item.files.filter(f=>ext[type].test(f.name))
  const base=type==='video'?'成片':'封面',wide=k==='bili'
  const stem=[labels[k].toLowerCase()+'_'+base]
  if(['dy','xhs','wxv','bili'].includes(k))stem.push(base+'_'+(type==='video'?(wide?'横版':'竖版'):(wide?'16x9':'3x4')))
  stem.push(base)
  if(k==='dy'&&type==='cover'&&(manual==='@frame'||(!files.length&&!manual)))return {files,frame:true}
  if(manual)return {files,file:files.find(f=>f.name===manual),why:manual===item.splitFile?'独立成片':'已绑定',error:'原绑定文件缺失'}
  if(type==='cover'&&files.length&&files.every(f=>f.manualOnly))return {files,error:'共用或同名封面请手选'}
  for(const [i,name] of stem.entries()){
   const hits=files.filter(f=>!f.manualOnly&&f.name.replace(ext[type],'').toLowerCase()===name)
   if(hits.length>1)return {files,error:'有多个版本，请手选'}
   if(hits.length)return {files,file:hits[0],why:i===0?'平台专用':name===base?'通用素材':'比例模板'}
  }
  return {files,error:files.length?'请选择文件':'目录内缺少文件'}
 }
 function info(k){
  const d=merged(k),v=match(k,'video'),c=match(k,'cover'),errors=[]
  if(!d.account.trim()||k!=='dy'&&textKey(d.account)===textKey(pendingAccount))errors.push('未填目标账号')
  if(!d.title.trim())errors.push('未填标题')
  if(!v.file)errors.push('成片'+v.error)
  if(!c.file&&!c.frame)errors.push('封面'+c.error)
  if(v.file?.size===0||c.file?.size===0)errors.push('所选文件为空')
  const duplicate=jobs().find(j=>j.workId===item.id&&j.platform===k&&j.state!=='cancelled'&&
   (textKey(j.account)===textKey(d.account)||[j.account,d.account.trim()].includes(pendingAccount)))
  if(duplicate)errors.push(status[duplicate.state]+'，请查看任务记录')
  return {...d,platform:k,video:v.file?.name||'',cover:c.file?.name||'',frame:c.frame,errors,duplicate}
 }
 function platformBar(){
  const targets=visibleKeys(),checked=new Set(selected()),all=targets.every(k=>checked.has(k))
  const action=group==='all'?(all?'取消全选':'全选平台'):(all?'取消本组':'全选本组')
  const groups=Object.entries(regionLabels).map(([key,label])=>{
   const members=regionMembers(key),n=members.filter(s=>checked.has(s.id)).length
   return [key,label,n+'/'+members.length]
  }).concat([['all','全部平台','']])
  return `<div class="pTop"><div class="row spread wrap"><div class="row"><h3>发布到</h3>
   <div id="pRegions" role="group" aria-label="发布平台分组">${groups.map(([key,label,count])=>`<button type="button" data-pub="region" data-key="${key}" aria-pressed="${group===key}" aria-controls="pTargets">${label}${count?'<span>'+count+'</span>':''}</button>`).join('')}</div></div>
   <div class="row"><span id="pSelected" aria-live="polite">已选 ${checked.size} / ${keys.length}</span>${b('all',action,'','link')}</div></div>
  <div id="pTargets" class="pPlatforms" role="group" aria-label="${regionLabels[group]||'全部平台'}" data-region="${group}">${targets.map(k=>`<label class="pTarget" title="${esc(labels[k]+' · '+accountLabel(k))}">${symbol(k)}<span class="fill"><strong>${esc(labels[k])}</strong><small id="pLabel-${k}">${esc(accountLabel(k))}</small></span><input type="checkbox" aria-label="${esc(labels[k])}" data-platform="${esc(k)}" ${checked.has(k)?'checked':''}></label>`).join('')}</div></div>`
 }
 function redrawPlatformBar(){
  const bar=pane.querySelector('.pTop')
  if(bar)bar.outerHTML=platformBar()
 }
 function draw(){
  ++watchId
  document.querySelectorAll('#publishHead .pnav').forEach(el=>el.setAttribute('aria-pressed',el.dataset.key===tab))
  const count=jobs().filter(j=>!['done','cancelled'].includes(j.state)).length
  $('pJobTab').textContent='任务记录'+(count?' · '+count:'')
  if(tab==='jobs')return drawJobs()
  if(tab==='library')return drawLibrary()
  const empty=`<div class="pBlank">${icon('folder')}<h2>把第一件作品加入发布库</h2><p>选好平台，导入存放视频的文件夹。一个文件夹里有多条视频也能分别建稿。<br>已有多个作品文件夹，可以一次导入整个素材库。</p><div class="row">${b('import','导入作品文件夹','','primary')}${b('library','选择素材库')}</div><p>${b('guide','查看文件命名和匹配规则','','link')}</p></div>`
  pane.innerHTML=`<div class="pEdit">${platformBar()}${!item?empty:`<div class="pColumns"><div class="pFields"><div class="row spread"><h3>待发作品</h3><div class="row">${multiple(item)?b('separate','按视频分稿','','link'):''}${b('rescan','刷新素材','','link')}${b('guide','匹配规则','','link')}</div></div>
  <select id="pWork" aria-label="待发作品">${folders().map(w=>{const dir=w.path.split(/[\\/]/).pop();return opt(w.id,w.name+(dir!==w.name?'　·　'+dir:''),item.id)}).join('')}</select>
  <div class="pTabs" id="pTabs"></div><div id="pDraft"></div></div><div class="pInspect" id="pInspect"></div></div>
  <div class="row spread pBar"><div><div id="pSummary" aria-live="polite"></div><span class="pDim" id="pSaveState">${dirty?'有未保存的修改':'草稿已保存'}</span></div>
  <div class="row">${b('save','保存草稿')}${b('export','导出资料')}${b('review','核对发布清单'+icon('chevron'),'','primary')}</div></div>`}</div>`
  if(item){drawTabs();drawFields();drawPreview();update()}
 }
 function drawTabs(){
  $('pTabs').innerHTML=['common',...selected()].map(k=>`<button data-pub="tab" data-key="${k}" aria-pressed="${editor===k}">${labels[k]||'通用文案'}${k!=='common'&&changed(k)?'<i class="editMark" title="本平台有独立文案"></i>':''}</button>`).join('')
 }
 function drawFields(){
  const d=merged(editor)
  $('pDraft').innerHTML=`<div class="row spread pRow"><label for="pTitle">标题</label><div class="row"><small id="pLength"></small>${b('suggest','按模板拟标题','','link')}${b('copy','复制标题','title','link')}</div></div>
   <input id="pTitle" value="${esc(d.title)}" maxlength="4096" placeholder="输入标题，或点上方按模板拟标题">
   <div class="row spread pRow"><label for="pBody">正文</label>${b('copy','复制正文和话题','body','link')}</div>
   <textarea id="pBody" rows="4" maxlength="50000" placeholder="写下这件作品的用料、工艺和看点">${esc(d.body)}</textarea>
   <div class="row spread pRow">关键词与话题<small id="pTagCount"></small></div><div class="pTags" id="pTags"></div>
   <div class="row"><input class="fill" id="pNewTag" placeholder="输入关键词后按回车，可用空格或逗号分隔" maxlength="128">${b('tagAdd','添加话题')}</div>
   <div class="line row spread"><span class="small">${editor==='common'?'通用稿会同步到各平台，单独改过的字段会保留。':'只改'+labels[editor]+'，其他平台的稿件不受影响。'}</span>${editor!=='common'?b('inherit','恢复通用稿','','link'):b('template','套用旧稿','','link')}</div>`
  drawTags()
 }
 function drawTags(){
  const d=merged(editor),words=[...new Set([...item.draft.keywords,...d.tags,'传统木工','榫卯','手工制作','木工教程','木作日常'])]
  $('pTagCount').textContent='已选 '+d.tags.length+' 个'
  $('pTags').innerHTML=words.map(t=>`<button aria-pressed="${d.tags.includes(t)}" data-pub="tag" data-key="${esc(t)}"># ${esc(t)}</button>`).join('')
 }
 function filePicker(type,label){
  const m=match(site,type),v=profile(site)[type]
  const auto=m.frame&&!v?frameLabel+'（无单独图片）':'自动匹配'+(m.file&&!v?' · '+m.file.name:'')
  const skip=site==='dy'&&type==='cover'&&(m.files.length||v)?opt('@frame',frameLabel,v):''
  return `<div class="row spread pRow"><label for="p-${type}">${label}</label><span class="row">${m.file?'<small>'+m.why+'</small>'+b('reveal','定位',type,'link'):m.frame?'<small>上传后核对</small>':'<small class="pWarn">'+m.error+'</small>'}</span></div>
  <select id="p-${type}" data-media="${type}">${opt('',auto,v)}${skip}${v&&!m.file&&!m.frame?opt(v,'缺失 · '+v,v):''}${m.files.map(f=>opt(f.name,f.name,v)).join('')}</select>`
 }
 function drawPreview(){
  const token=++watchId,box=$('pInspect')
  if(!site){box.innerHTML='<h3>发布预览</h3><div class="pBlank"><p>请在上方勾选平台，核对目标账号、成片和封面。</p></div>';return}
  const d=info(site)
  const pickable=['video','cover'].filter(key=>!d[key]&&!profile(site)[key]&&match(site,key).files.length===1)
  box.innerHTML=`<div class="row spread"><h3>发布预览</h3><select id="pSite" aria-label="预览平台">${selected().map(k=>opt(k,labels[k],site)).join('')}</select></div>
  <div class="pView"><div id="pCover" class="pCover">${d.cover?'正在预览…':d.frame?'后台选封面':'请选择封面'}</div><div class="fill" id="pPreview"></div></div>
  <div class="row spread pRow"><label for="pAccount">目标账号</label>${site==='dy'?b('currentAccount','用当前登录账号','','link'):'<small>请与后台登录账号核对</small>'}</div>
  <input id="pAccount" placeholder="输入${labels[site]}账号名称或账号 ID" maxlength="256" value="${esc(d.account)}">
  ${pickable.length?b('sole','选用目录中唯一的'+pickable.map(t=>t==='video'?'成片':'封面').join('和'),'','link'):''}
  ${filePicker('video','发布成片')}<div id="pVideoMeta" class="pDim"></div>${filePicker('cover','视频封面')}
  <div class="row spread pRow"><label for="pMount">商品或链接</label><small>仅供后台挂载核对</small></div>
  <input id="pMount" placeholder="选填，商品编号、平台链接或备注" maxlength="4096" value="${esc(d.mount)}">
  <div id="pCheck" style="margin-top:9px"></div>`
  if(d.video)api('video',{id:item.id,file:d.video}).then(description=>{
   if(token!==watchId||!$('pVideoMeta'))return
   const size=item.files.find(f=>f.name===d.video).size
   $('pVideoMeta').textContent=sizeText(size)+' · '+(description||'规格未知，请定位成片核对')
  }).catch(e=>{if(token===watchId&&$('pVideoMeta'))$('pVideoMeta').textContent=e.message})
  if(d.cover)api('thumbnail',{id:item.id,file:d.cover}).then(url=>{
   if(token!==watchId||!$('pCover'))return
   const image=document.createElement('img');image.alt='所选封面'
   image.onload=()=>{if(token===watchId)$('pCover')?.classList.toggle('pWide',image.width>image.height*1.4)}
   image.onerror=()=>{if(token===watchId&&$('pCover'))$('pCover').textContent='无法预览，请定位文件核对'}
   image.src=url;$('pCover').replaceChildren(image)
  }).catch(e=>{if(token===watchId&&$('pCover'))$('pCover').textContent=e.message})
 }
 function update(){
  $('pLength').textContent=Array.from(merged(editor).title).length+' 字'
  const all=selected().map(info),ready=all.filter(d=>!d.errors.length)
  if(site){
   const d=info(site)
   const caption=$('pLabel-'+site)
   if(caption){
    caption.textContent=accountLabel(site)
    caption.closest('label').title=labels[site]+' · '+caption.textContent
   }
   $('pPreview').innerHTML='<strong>'+esc(d.title||'标题待填写')+'</strong><div class="pDetail">'+esc(d.body)+'</div><div class="pStatus">'+esc(tagText(d.tags))+'</div>'
   $('pCheck').className=d.errors.length||d.mount?'pWarn':'pStatus'
   $('pCheck').textContent=d.errors.join(' · ')||(d.account===pendingAccount?'未读取登录信息，请在后台核对账号。':d.mount?'需到平台核实挂载权限和目标。':'资料已选齐，上传前请核对后台要求。')
  }
  $('pSummary').textContent=all.length?ready.length+' / '+all.length+' 个平台可创建任务':'勾选目标平台后可创建发布任务'
  pane.querySelector('[data-pub=review]').disabled=!all.length
 }

 function guide(){
  pop('作品文件怎么放',`<p>一个目录放多条视频时，可选一条导入或全部分稿。新稿用文件名拟标题，并优先绑定唯一同名封面，如「木凳.mp4」和「木凳.jpg」。没有图片时，抖音可在后台处理封面。</p><p>同一作品有多个版本时，选择「作为一件作品」，也可按下面的方式放置。</p>
  <div class="pFiles">AM-001_鲁班锁拆装 ＼
　成片_竖版.mp4　　封面_3x4.jpg
　成片_横版.mp4　　封面_16x9.jpg
　小红书_封面.jpg　（平台专用，可选）
　发布资料.json　　 （导出的文案，可选）</div>
  <h3>成片与封面分别匹配</h3><p>优先使用手选文件，其次找平台专用文件，如「YouTube_成片.mp4」。抖音、小红书、视频号优先竖版，哔哩哔哩优先横版。其他平台不预设比例。最后找通用文件「成片.mp4」和「封面.jpg」。文件重名或丢失请手选。</p>
  <h3>导入后在本机编辑</h3><p>首次导入会读取发布资料。重新扫描只更新文件列表，保留已保存的文案。支持 MP4、MOV、M4V、WebM 及 JPG、PNG、WebP。请单独备份素材，迁移包只带发布记录和稿件。</p>
  <h3>由你在各平台提交</h3><p>任务中可复制文件路径和文案。标有「可打开后台」的平台提供入口，其余平台请自行打开。登录、上传、添加商品和提交都由你在平台完成。确认发布后登记作品链接或编号，结果不明请登记「结果待核对」。</p>`)
 }
 function importDialog(library){
  pop(library?'选择素材库':'导入作品',`<p>${library?'选择包含多个作品文件夹的上级目录，或直接选择存放视频的目录。':'选择存放视频的文件夹。文件会保留在原位置。'}</p>
  <div class="row"><input class="fill" id="pFolder" aria-label="文件夹路径" aria-describedby="pImportHint notice" value="${esc(library?data.root:'')}" placeholder="粘贴本机文件夹路径，或点右侧浏览">${b('choose','浏览…')}</div>
  <div id="pBrowse" hidden></div>
  <p id="pImportHint" role="status">输入路径后按回车或点击下方按钮。导入只保存本机草稿，不会上传视频。</p>`,b('scan',library?'扫描素材库':'导入作品',library?'library':'single','primary'))
  $('pFolder').focus();$('pFolder').select()
 }
 function folderPath(){
  return $('pFolder').value.replace(/[\u200e\u200f]/g,'').trim().replace(/^"(.*)"$/,'$1')
 }
 async function browse(path){
  const panel=$('pBrowse'),input=$('pFolder')
  panel.hidden=false
  panel.innerHTML='<small>正在读取本机文件夹…</small>'
  let level
  try{level=await api('browse',{path})}
  catch(err){
   if(panel.isConnected)panel.innerHTML=b('folderLevel','从本机磁盘开始选择','','link')
   throw err
  }
  if(!panel.isConnected)return
  const dir=level.path,root=!dir
  input.value=dir
  const row=name=>b('folderLevel',icon('folder')+'<span>'+esc(name)+'</span>',root?name:dir.replace(/[\\/]+$/,'')+'\\'+name,'pFolderEntry')
  panel.innerHTML=`<div class="row spread"><b class="fill pPath" title="${esc(dir)}">${esc(dir||'选择本机磁盘')}</b>
   ${root?'':b('folderLevel','上一级',level.parent,'link')+(level.parent?b('folderLevel','本机磁盘','','link'):'')}${b('hideFolders','收起','','link')}</div>
   <div class="pFolderEntries">${level.folders.map(row).join('')||'<small>'+(root?'未找到可用磁盘':'没有下级文件夹')+'</small>'}</div>
   ${root?'':`<div class="row spread"><span>当前目录有 ${level.videos} 条视频</span>${b('useFolder','使用此文件夹',dir)}</div>`}`
 }
 function splitDialog(path,found){
  const {videos,covers,sizes,manifest,subdirs}=found
  if(!videos.length)throw Error('当前目录没有成片，请重新选择文件夹。')
  pop('找到 '+videos.length+' 条视频',`<p id="pSource">${esc(path)}</p>
   <label for="pSingle">选择要发布的视频</label><select id="pSingle">${videos.map(name=>opt(name,name+'　·　'+sizeText(sizes[name]))).join('')}</select>
   <p>单独建稿会绑定成片，用文件名拟标题。${covers.length?'同名图片可作为封面。':'没有单独的图片，抖音可在上传后处理封面。'}</p>
   <div class="kbox">分稿只保存到本机，已有稿件会保留。${manifest?'单独建稿将忽略目录里的「发布资料.json」。':''}不会批量发布。</div>
   <div class="row wrap">${b('group','作为一件作品','','link')}${subdirs?b('children','扫描子目录','','link'):''}</div>`,
   (videos.length>1?b('splitAll','全部分稿（'+videos.length+' 条）'):'')+b('splitOne','只导入所选视频','','primary'))
  $('pSource').dataset.manifest=manifest?'1':'0'
 }
 async function scan(path,library,{refresh=null,mode='auto',only='',confirmSplit=false}={}){
  if(!path)throw Error('请先选择一个文件夹。')
  await flushDraft()
  const initial=selected().slice()
  if(mode==='auto'&&!refresh){
   const found=await api('probe',{path}),vs=found.videos
   if(vs.length&&(library||(!found.manifest&&vs.length>1)))return splitDialog(path,found)
   const isTemplate=file=>/^成片(_竖版|_横版)?\./.test(file)||keys.some(k=>file.toLowerCase().startsWith(labels[k].toLowerCase()+'_成片.'))
   if(!library&&!found.manifest&&vs.length===1&&!isTemplate(vs[0])){
    mode='split';only=vs[0]
   }
  }
  const split=mode==='split'||!!refresh?.splitFile
  const r=await api('import',{path,library,split,only:refresh?.splitFile||only,confirmSplit:confirmSplit||!!refresh?.splitFile,selected:initial})
  close()
  const id=(!refresh&&!library?r.imported[0]:null)||item?.id
  setData(r,id)
  if(item&&initial.length&&!refresh&&!library&&r.imported.length&&(!split||!selected().length)){item.draft.selected=initial;mark();await flushDraft()}
  tab=library||(refresh&&tab==='library')?'library':'edit';editor='common';site=selected()[0]||'';draw();pane.scrollTop=0
  const msg='已读取 '+r.imported.length+' 件作品'+(split&&r.imported.length>1?'，可在「待发作品」中切换':r.imported.length===1&&!refresh&&!library?' · '+item.name:'')
  if(r.warnings.length)pop(msg,'<div class="pProof">'+esc(r.warnings.join('\n'))+'</div>')
  else toast(msg)
 }
 function drawLibrary(){
  pane.innerHTML=`<div class="pList"><div class="row spread wrap"><h2>素材库　<small>${folders().length} 件作品</small></h2><div class="row">${b('guide','匹配规则','','link')}${data.root?b('refreshRoot','刷新素材库'):''}${b('library',data.root?'更换素材库':'选择素材库')}</div></div>
   <p class="pDim" style="margin:8px 0 15px">${esc(data.root||'选择存放各个作品文件夹的上级目录，也可单独导入一件作品。')}</p>
   <input id="pSearch" placeholder="搜索作品、文件夹或标题" value="${esc(search)}"><div id="pWorkList"></div></div>`
  drawWorkList()
 }
 function drawWorkList(){
  const all=folders().filter(w=>textKey([w.name,w.path,w.draft.common.title,...w.draft.keywords].join(' ')).includes(textKey(search)))
  $('pWorkList').innerHTML=all.map(w=>{
   const count=jobs().filter(j=>j.workId===w.id&&j.state!=='cancelled').length
   return `<article class="row"><div class="fill"><h3>${esc(w.name)}</h3><div class="pPath pDim" title="${esc(w.path)}">${esc(w.path)}</div>
    <p>${w.files.filter(f=>ext.video.test(f.name)).length} 条成片　${w.files.filter(f=>ext.cover.test(f.name)).length} 张图片　${count} 个任务</p></div>
    ${!jobs().some(j=>j.workId===w.id)?b('remove','移除',w.id,'link'):''}${b('rescan','刷新',w.id)}${b('edit','编辑发布',w.id,'primary')}</article>`
  }).join('')||'<div class="pBlank"><p>'+(search?'没有找到符合条件的作品。':'还没有导入作品。')+'</p>'+b('import','导入作品文件夹','','primary')+'</div>'
 }
 function suggestions(){
  const d=merged(editor),name=item.name.replace(/^[a-z]*[-_]?\d+[_\- ]+/i,'').trim()||item.name
  const t=d.tags.find(t=>!name.includes(t))||'木作手记'
  const titles=[name,t+'｜'+name,name+'，你会先看哪一步？','跟着阿木爷爷看'+name]
  pop('为'+(labels[editor]||'通用稿')+'拟标题','<p>按作品名与已选关键词组合。选择后可以继续编辑，请核对是否与成片相符。</p>'+titles.map(t=>b('useTitle',esc(t)+icon('chevron'),t,'pPick')).join(''))
 }
 function customize(){
  const draft=item.draft
  const other=folders().filter(w=>w!==item)
  pop('套用已有作品的文案','<p>替换当前通用标题、正文和话题。各平台独立修改的字段、账号、成片、封面和挂载信息均保留。</p>'+
   (other.length?'<select aria-label="选择已有作品" id="pTemplate">'+other.map(w=>opt(w.id,w.name+' · '+(w.draft.common.title||'无通用标题'))).join('')+'</select>':'<p>暂无其他作品，导入第二件作品后即可使用。</p>'),
   other.length?b('apply','套用通用稿','','primary'):'')
 }
 const proof=d=>`<div class="pProof"><strong>${esc(d.title||'未填标题')}</strong><br>${esc(fullBody(d))}</div>
   <div class="pDim">成片　${esc(d.video||'未选择')}　 · 　封面　${esc(d.cover||(d.frame||d.platform==='dy'&&d.state?frameLabel:'未选择'))}</div>
   <div class="${d.mount?'pWarn':'pDim'}">挂载　${esc(d.mount||'不挂载')}${d.mount?'（需在平台手动设置）':''}</div>`
 function reviewList(){
  const rows=selected().map(info)
  const good=rows.filter(d=>!d.errors.length),linked=good.filter(d=>hasPortal(d.platform))
  const open=linked.length?'<select class="pBrowser" aria-label="后台浏览器" id="pLaunch">'+[['default','默认浏览器'],['chrome','Chrome'],['edge','Edge']].map(([v,t])=>opt(v,t,engine)).join('')+'</select>':''
  confirmed={id:item.id,rev:item.rev,targets:good.map(({platform,video,cover})=>({platform,video,cover}))}
  pop('核对发布清单',`<div class="kbox">${esc(item.name)} · 已选 ${rows.length} 个平台。这里只创建本机任务，上传、挂载和提交由你在创作后台完成。</div>`+
   rows.map(d=>`<div class="line"><div class="row">${symbol(d.platform)}<b class="fill">${labels[d.platform]}　${esc(d.account||'未填目标账号')}</b><small>${accessLabel(d.platform)}</small>${b('fix','修改',d.platform,'link')}</div>
   ${proof(d)}${d.errors.length?'<div class="pWarn">本次跳过 · '+esc(d.errors.join('，'))+'</div>':''}</div>`).join(''),
   (good.length?open+b('create','仅创建 '+good.length+' 个任务','',linked.length?'':'primary')+
    (linked.length?b('createOpen','创建 '+good.length+' 个任务并打开 '+linked.length+' 个后台','','primary'):''):'<span class="pWarn">请修改缺失项或检查已有任务。</span>'))
 }
 function drawJobs(){
  const all=jobs().filter(j=>!jobFilter||j.state===jobFilter)
  pane.innerHTML=`<div class="pList"><div class="row spread"><h2>任务记录　<small>${all.length} 条</small></h2>
   <div class="row"><select id="pFilter" class="pShort" aria-label="任务状态">${opt('','全部状态',jobFilter)}${Object.entries(status).map(([s,t])=>opt(s,t,jobFilter)).join('')}</select>
   ${all.some(j=>hasPortal(j.platform))?`<select id="pEngine" aria-label="创作后台浏览器" class="pShort">${[['default','默认浏览器'],['chrome','Chrome'],['edge','Edge']].map(([v,t])=>opt(v,t,engine)).join('')}</select>`:''}</div></div>
   <p style="margin:12px 0" class="kbox">先核对平台和账号，再到创作后台上传并提交。回到这里登记结果，结果不明时请先核实，避免重复发布。</p>
   ${all.map(j=>`<article><div class="row wrap">${symbol(j.platform)}<div class="fill"><strong>${labels[j.platform]}　${esc(j.account)}</strong>　<span class="pState ${j.state}">${status[j.state]}</span><p class="pDim">${esc(j.name)}　${esc(j.updated)}</p></div>
   ${j.state==='done'?b('comments','查看评论',j.id,'link'):''}${j.state==='ready'?'<small>'+accessLabel(j.platform)+'</small>':''}${b('handle',j.state==='ready'?'查看发布资料':'查看记录',j.id,j.state==='ready'?'primary':'')}</div>
   <div class="pItem"><strong>${esc(j.title)}</strong>　<span class="pDim">${esc(j.video)}</span>${j.mount?'<div class="pWarn">挂载　'+esc(j.mount)+'</div>':''}</div></article>`).join('')||
   '<div class="pBlank"><h2>暂无对应的发布任务</h2><p>核对作品和平台后，可在这里查看每份稿件和发布进度。</p>'+b('nav','新建发布','edit','primary')+'</div>'}</div>`
 }
 const job=id=>jobs().find(j=>j.id===id)
 function handle(id){
  const d=job(id),ready=d.state==='ready',done=d.state==='done',ended=done||d.state==='cancelled'
  const linked=hasPortal(d.platform)
  pop(labels[d.platform]+' · '+status[d.state],`<div class="row">${symbol(d.platform)}<div class="fill"><strong>${esc(d.account)}</strong><p>${esc(d.name)}　${esc(d.created)}</p></div></div>
   ${ready?'<div class="kbox">'+(linked?'请核对后台账号。':'请自行打开'+labels[d.platform]+'后台，核对账号后手动发布。')+'选择上传文件时，可在系统文件名框粘贴下方复制的路径，再按回车。</div>':''}
   ${proof(d)}
   ${ready?`<div class="pPair">${b('pathVideo','复制成片路径',id)}${d.cover?b('pathCover','复制封面路径',id):''}${b('copyTitle','复制标题',id)}${b('copyBody','复制正文和话题',id)}${b('locateVideo','定位成片',id)}${d.cover?b('locateCover','定位封面',id):''}</div>
    <div class="row wrap" style="margin-top:14px">${linked?b('portal',icon('open')+'打开'+labels[d.platform]+'后台',id,'primary'):''}${d.mount?b('copyMount','复制挂载信息',id):''}</div>`:''}
   ${ended?`<p>${esc(d.note)}</p>${done?(linked&&d.url?'<p>'+esc(d.url)+'</p>'+b('visit','打开作品',id):'<p>作品编号　'+esc(d.vid.slice(d.platform.length+1))+'</p>'):''}`:
   `<div class="line"><h3>登记平台结果</h3><p>只更新本机记录。${linked?'公开后填写完整作品链接，短链接请先在浏览器中打开。':'公开后填写平台提供的作品编号。导入评论时请使用相同账号和编号。'}</p>
   <select id="pResult" aria-label="发布结果">${opt('','选择实际结果…','')}${(ready?['review','unknown','done','cancelled']:['done','cancelled']).map(s=>opt(s,s==='cancelled'?'已核实未发布，取消任务':status[s])).join('')}</select>
   <label hidden id="pUrlBox">${linked?'作品完整网址<input id="pUrl" placeholder="https://" autocomplete="off">':'作品编号<input id="pVid" placeholder="填写编号，不含网址" autocomplete="off" maxlength="180"><small>1 至 160 位，仅限英文字母、数字、下划线、点和连字符</small>'}</label>
   <label>备注<input id="pNote" maxlength="4096" value="${esc(d.note)}" placeholder="取消时必须填写核实依据"></label></div>`}`,
   ended?'':b('state','保存发布结果',id,'primary'))
 }
 async function copy(text){
  if(!text)throw Error('当前内容为空。')
  await call('clipboard',{text});toast('已复制到剪贴板。')
 }
 function tagChange(t){
  const tags=new Set(merged(editor).tags)
  if(tags.has(t))tags.delete(t);else tags.add(t)
  profile(editor).tags=[...tags]
  if(!item.draft.keywords.includes(t))item.draft.keywords.push(t)
  mark();drawTabs();drawTags();update()
 }
 function changeSelection(next){
  if(item){item.draft.selected=next;mark()}else pending=next
  if(!next.includes(site))site=next[0]||''
  if(editor!=='common'&&!next.includes(editor))editor='common'
  draw()
 }
 function editPlatform(k){
  editor=k;if(k!=='common')site=k
  drawTabs();drawFields();drawPreview();update()
 }

 async function command(a,k){
  if(!data&&a!=='reload')return
  switch(a){
   case 'reload':await enter();break
   case 'guide':guide();break
   case 'import':importDialog(false);break
   case 'library':importDialog(true);break
   case 'choose':await browse(folderPath());break
   case 'folderLevel':await browse(k);break
   case 'useFolder':case 'hideFolders':{
    if(a==='useFolder')$('pFolder').value=k
    $('pBrowse').hidden=true;$('pFolder').focus();break
   }
   case 'scan':await scan(folderPath(),k==='library');break
   case 'separate':await flushDraft();splitDialog(item.path,await api('probe',{path:item.path}));break
   case 'group':case 'children':case 'splitAll':case 'splitOne':{
    const src=$('pSource'),only=a==='splitOne'?$('pSingle').value:''
    if(a==='splitOne'&&!only)throw Error('请选择要导入的视频。')
    await scan(src.textContent,a==='children',{mode:a.startsWith('split')?'split':'group',only,confirmSplit:src.dataset.manifest==='1'});break
   }
   case 'rescan':{
    const w=k?folders().find(w=>w.id===k):item
    await scan(w.path,false,{refresh:w});break
   }
   case 'refreshRoot':await scan(data.root,true,{refresh:true});break
   case 'nav':await flushDraft();tab=k;draw();pane.scrollTop=0;break
   case 'edit':await flushDraft();switchItem(k);break
   case 'remove':pop('从素材库移除？','<p>将移除这件作品在工作台内的稿件，原始视频、封面和文件夹会保留。</p>',b('removeOK','确认移除',k,'primary'));break
   case 'removeOK':setData(await api('remove',{id:k}));close();draw();break
   case 'region':{
    if(k!=='all'&&!Object.hasOwn(regionLabels,k))return
    group=k;redrawPlatformBar()
    $('pRegions').querySelector('[aria-pressed=true]').focus({preventScroll:true})
    break
   }
   case 'all':{
    const targets=visibleKeys(),chosen=new Set(selected())
    const clear=targets.every(key=>chosen.has(key))
    changeSelection(keys.filter(key=>targets.includes(key)?!clear:chosen.has(key)))
    pane.querySelector('[data-pub=all]').focus({preventScroll:true})
    break
   }
   case 'tab':editPlatform(k);break
   case 'tag':tagChange(k);break
   case 'currentAccount':{
    if(site!=='dy')return
    profile(site).account=pendingAccount;mark();drawPreview();update();break
   }
   case 'sole':{
    for(const f of ['video','cover']){
     const m=match(site,f)
     if(!m.file&&!profile(site)[f]&&m.files.length===1)profile(site)[f]=m.files[0].name
    }
    mark();drawPreview();update();break
   }
   case 'tagAdd':{
    const added=$('pNewTag').value.split(/[\s,，;；、#＃]+/).filter(Boolean)
    if(!added.length)throw Error('请填写关键词。')
    profile(editor).tags=[...new Set([...merged(editor).tags,...added])]
    item.draft.keywords=[...new Set([...item.draft.keywords,...added])]
    $('pNewTag').value='';mark();drawTags();drawTabs();update();break
   }
   case 'inherit':pop('恢复通用文案？','<p>将替换'+labels[editor]+'的独立标题、正文与话题。账号、文件选择和挂载保持不变。</p>',b('inheritOK','恢复通用文案',editor,'primary'));break
   case 'inheritOK':for(const f of ['title','body','tags'])delete profile(k)[f];mark();close();editPlatform(k);break
   case 'suggest':suggestions();break
   case 'useTitle':profile(editor).title=k;mark();close();editPlatform(editor);$('pTitle').focus();break
   case 'template':customize();break
   case 'apply':{
    const old=folders().find(w=>w.id===$('pTemplate').value).draft
    item.draft.common=JSON.parse(JSON.stringify(old.common));item.draft.keywords=[...new Set([...item.draft.keywords,...old.keywords])]
    mark();close();editPlatform('common');break
   }
   case 'copy':await copy(k==='title'?merged(editor).title:fullBody(merged(editor)));break
   case 'reveal':await api('reveal',{id:item.id,file:info(site)[k],kind:k});break
   case 'save':await flushDraft();toast('草稿已保存到本机。');break
   case 'export':await flushDraft();toast('已保存到 '+await api('export',{id:item.id}));break
   case 'review':await flushDraft();reviewList();break
   case 'fix':close();editPlatform(k);$('pAccount').focus();break
   case 'create':case 'createOpen':{
    if(!confirmed||!confirmed.targets.length||dirty||item.id!==confirmed.id||item.rev!==confirmed.rev)throw Error('稿件已更改，请重新核对。')
    const request=confirmed,oldIds=new Set(jobs().map(j=>j.id))
    if(a==='createOpen'&&!request.targets.some(d=>hasPortal(d.platform)))throw Error('所选平台需要自行打开后台。')
    engine=$('pLaunch')?.value||engine
    setData(await api('create',request));confirmed=null;close();tab='jobs';jobFilter='';draw();pane.scrollTop=0
    if(a==='createOpen'){
     const errors=[]
     for(const j of jobs().filter(j=>!oldIds.has(j.id)&&j.workId===request.id&&j.state==='ready'&&hasPortal(j.platform))){
      try{await api('portal',{id:j.id,engine})}catch(e){errors.push(labels[j.platform]+' · '+e.message)}
     }
     if(errors.length)pop('任务已保存，以下后台未能打开','<div class="pProof">'+esc(errors.join('\n'))+'</div>')
     else toast(request.targets.some(d=>!hasPortal(d.platform))?'已请求打开可用后台。其他平台请自行打开，核对账号后手动发布。':'已请求打开后台，请核对账号后手动发布。')
     break
    }
    toast('已创建 '+request.targets.length+' 个本机任务，请在对应后台完成发布。');break
   }
   case 'handle':handle(k);break
   case 'copyTitle':await copy(job(k).title);break
   case 'copyBody':await copy(fullBody(job(k)));break
   case 'copyMount':await copy(job(k).mount);break
   case 'pathVideo':case 'pathCover':await copy(await api('path',{job:k,kind:a==='pathVideo'?'video':'cover'}));break
   case 'locateVideo':case 'locateCover':await api('reveal',{job:k,kind:a==='locateVideo'?'video':'cover'});break
   case 'portal':case 'visit':{
    if(!hasPortal(job(k).platform))throw Error('请自行打开该平台。')
    await api(a,{id:k,engine});break
   }
   case 'state':{
    const state=$('pResult').value
    if(!state)throw Error('请先选择实际发布结果。')
    const payload={id:k,state,note:$('pNote').value.trim()}
    if(state==='done'){
     if(hasPortal(job(k).platform))payload.url=$('pUrl').value.trim()
     else payload.vid=$('pVid').value.trim()
    }
    setData(await api('state',payload));close();jobFilter='';draw();toast('已更新本机记录。');break
   }
   case 'comments':{
    const j=job(k),o=await call('list',{platform:j.platform,work:'all'})
    const hit=o.options.find(x=>x.platform===j.platform&&j.vid&&x.vid===j.vid&&x.account===j.account)||
     (j.url&&o.options.find(x=>x.platform===j.platform&&x.url===j.url&&x.account===labels[j.platform]+'网页'))
    if(!hit)throw Error('当前找不到该作品，请核对登记的账号与作品编号。')
    await changeScope(j.platform,hit.key,0,false);break
   }
  }
 }
 document.addEventListener('click',async ev=>{
  const el=ev.target.closest('button[data-pub]')
  if(!el||el.disabled||section!=='publish'||list.demo)return
  if(busy){if($('pFolder'))toast('正在读取本机资料，请稍候。');return}
  const input=$('pFolder'),hint=$('pImportHint'),task=el.dataset.pub
  const scanButton=input&&$('dc').querySelector('[data-pub=scan]')
  const idleHint=hint?.textContent
  if(input){
   $('notice').textContent=''
   input.readOnly=true;scanButton.disabled=true
   hint.textContent=task==='scan'?'正在检查视频并导入本机草稿…':'正在读取文件夹…'
  }
  busy=true;el.disabled=true
  try{await command(el.dataset.pub,el.dataset.key||'')}
  catch(err){
   toast(err.message||'操作失败，请检查本机资料。')
   if(input?.isConnected){input.focus();$('notice').scrollIntoView({block:'nearest'})}
  }
  finally{
   if(input?.isConnected){input.readOnly=false;scanButton.disabled=false;hint.textContent=idleHint}
   el.disabled=false;busy=false
  }
 })
 $('dc').addEventListener('keydown',e=>{
  if(e.target.id!=='pFolder'||e.isComposing||e.key!=='Enter')return
  e.preventDefault()
  if(!e.repeat)$('dc').querySelector('[data-pub=scan]')?.click()
 })
 $('dc').addEventListener('input',e=>{
  if(e.target.id==='pFolder'){$('pBrowse').hidden=true;$('notice').textContent=''}
 })
 pane.addEventListener('input',e=>{
  const el=e.target
  if(el.id==='pSearch'){search=el.value;drawWorkList();return}
  if(!item)return
  const f={pTitle:'title',pBody:'body',pMount:'mount',pAccount:'account'}[el.id]
  if(!f)return
  profile(f==='account'||f==='mount'?site:editor)[f]=el.value
  mark();drawTabs();update()
 })
 pane.addEventListener('change',async e=>{
  const el=e.target,k=el.dataset.platform
  if(k){
   if(el.checked){site=k;if(editor!=='common')editor=k}
   changeSelection(keys.filter(x=>x===k?el.checked:selected().includes(x)))
   pane.querySelector('[data-platform="'+k+'"]')?.focus({preventScroll:true})
   return
  }
  if(el.id==='pWork'){
   const id=el.value
   try{await flushDraft();switchItem(id)}
   catch(err){el.value=item.id;toast(err.message)}
  }
  if(el.id==='pSite'){site=el.value;editPlatform(editor==='common'?'common':site)}
  if(el.dataset.media){profile(site)[el.dataset.media]=el.value;mark();drawPreview();update()}
  if(el.id==='pEngine')engine=el.value
  if(el.id==='pFilter'){jobFilter=el.value;drawJobs()}
 })
 $('dc').addEventListener('change',e=>{if(e.target.id==='pResult')$('pUrlBox').hidden=e.target.value!=='done'})
 pane.addEventListener('keydown',e=>{
  if(e.isComposing)return
  if(e.target.id==='pNewTag'&&e.key==='Enter'){e.preventDefault();pane.querySelector('[data-pub=tagAdd]').click()}
  if(e.ctrlKey&&e.key.toLowerCase()==='s'){e.preventDefault();pane.querySelector('[data-pub=save]')?.click()}
 })
 return {enter,syncRegion,flush:flushDraft,reset:resetState}
})()

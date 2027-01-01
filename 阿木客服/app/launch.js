// An extension-owned page for explicit per-site access. Never accept messages from web pages.
if(location.protocol==='chrome-extension:'&&location.pathname==='/access.html'){
  const selected=new URLSearchParams(location.search).get('sites')?.split(',')||[]
  for(const button of document.querySelectorAll('button[data-host]')){
    if(!selected.includes(button.id))continue
    button.hidden=false
    button.onclick=async()=>{
      const origins=['https://'+button.dataset.host+'/*']
      const granted=await chrome.permissions.request({origins}).catch(()=>false)
      if(granted){button.disabled=true;button.textContent='已允许 · '+button.dataset.host}
      document.getElementById('status').textContent=granted?'全部确认后自动继续。':'未授权，可重试或关闭此页。'
    }
  }
}
if (/^http:\/\/127\.0\.0\.1:\d+\/amu-v1\/[a-f0-9]{48}$/.test(location.href)) {
  chrome.runtime.sendMessage({type:'amu.start'}).catch(()=>{})
}

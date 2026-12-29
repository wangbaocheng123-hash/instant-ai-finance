// Only the random loopback launch page. Never accept messages from web pages.
if (/^http:\/\/127\.0\.0\.1:\d+\/amu-v1\/[a-f0-9]{48}$/.test(location.href)) {
  chrome.runtime.sendMessage({type:'amu.start'}).catch(()=>{})
}

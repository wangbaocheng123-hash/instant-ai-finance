/* Synthetic API data, actual DOM and layout. No model or phone push. */
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {chromium}=require('playwright');
const {mount,sleep,item}=require('./title-translation-browser.cjs');
const url='https://www.zjky.cn/upload/file/2026/11/30/'+'a'.repeat(32)+'.pdf';
async function main(){
 const [dist,output]=process.argv.slice(2);fs.mkdirSync(output,{recursive:true});
 const browser=await chromium.launch({headless:true,executablePath:process.env.CHROMIUM_EXECUTABLE});
 try{
  for(const width of [390,1280]){
   const watch={events:[],counts:{total:0,home:0,zijin:0,configured:0,official_reachable:0,signals_detected:0,signals_delivered:0},sync:null,
    zijinBuybacks:{intervalSeconds:300,sources:[{key:'a',name:'紫金矿业A股官方公告',state:'ok',lastSuccessAt:'2026-12-01T00:00:00Z'},{key:'h',name:'紫金矿业H股官方公告',state:'error',lastSuccessAt:''}],
     signals:[{key:'a',title:'（H股）翌日披露报表',url,listing:'H',publishedOn:'2026-11-30',detectedAt:'2026-12-01T00:00:00Z',status:'delivered',verification:'updated',summary:'合成例：实际买入100股，已更新回购台账。',pipelineStatus:'已更新罗盘回购计划'},
      {key:'b',title:'回购进展公告',url,listing:'A',publishedOn:'2026-11-30',detectedAt:'2026-12-01T00:00:00Z',status:'delivered',verification:'review',summary:'累计数与逐日明细待对账。',pipelineStatus:'公告待核验，原台账保留'}]}};
   const state={watch,items:[{...item(1),title:'合成中文新闻'}],wallItems:[],cache:new Map(),requests:[],running:0,maxRunning:0,holdNext:false,fail:false,userAgent:width===390?'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Mobile/15E148 Safari/604.1':''};
   const {page,errors}=await mount(browser,dist,width,state);
   await page.locator('[data-target="watch-events"]').first().click();await sleep(300);
   const panel=page.locator('.zijin-buyback-signals');await panel.waitFor({state:'visible'});
   const text=await panel.innerText();
   for(const label of ['紫金矿业回购','H股栏目也可能披露A股回购','回购计划','具体时刻未提供','2026-11-30','已更新罗盘回购计划','原台账保留','最近读取失败'])assert(text.includes(label),label);
   assert.equal(await panel.locator('[data-reading="chinese"]').count(),2);
   const link=await panel.locator('[data-reading="original"]').first().getAttribute('href');
   assert(link.includes('www.zjky.cn'));
   assert.equal(state.requests.length,0,'Chinese public facts must not trigger title model requests');
   assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),'Page overflows horizontally');
   assert.deepEqual(errors,[]);await panel.screenshot({path:path.join(output,`buybacks-${width}.png`)});await page.close();
   console.log(JSON.stringify({width,sourceHealth:true,dateOnly:true,verifiedAndReviewSeparate:true,links:true,paidCalls:0}));
  }
 }finally{await browser.close();}
}
main().catch(error=>{console.error(error);process.exitCode=1;});

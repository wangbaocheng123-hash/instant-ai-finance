/* Run with built dist and two isolated responses from the live topic acceptance harness. */
const assert = require('node:assert/strict');
const {chromium} = require('playwright');
const path = require('node:path');
const fs = require('node:fs');
const [dist,out] = process.argv.slice(2);
const jobs = [0,1,2].map(n=>JSON.parse(fs.readFileSync(path.join(out,'actual'+n+'.json'),'utf8')));
const catalog={history:jobs.map(j=>({q:j.cfg.q,id:j.id,end:j.end,watch:''})),groups:[],watches:[],authors:jobs[1].cfg.authors,online:false};
async function main(){
 const browser=await chromium.launch({headless:true});
 try{
 for(const width of [1440,390,320]){
  const page=await browser.newPage({viewport:{width,height:width===1440?960:920},serviceWorkers:'block'});
  const errors=[];
  page.setDefaultTimeout(5000);
  page.on('pageerror',e=>errors.push(String(e)));
  let requestCount=0;
  await page.route('http://topic.test/**',async r=>{
    const u=new URL(r.request().url());
    if(u.pathname==='/api/topics'){
      const p=r.request().postDataJSON();
      if(p.action==='catalog')return r.fulfill({json:catalog});
      if(p.action==='view')return r.fulfill({json:jobs.find(j=>j.id===p.id)});
      if(p.action==='query'){
        requestCount++;
        const j=jobs.find(j=>j.cfg.q===p.q);
        if(j===jobs[0])await new Promise(resolve=>setTimeout(resolve,350));
        return r.fulfill({json:j});
      }
      if(p.action==='plan') return r.fulfill({json:{q:p.q,entities:[],aliases:[p.q],include:[],exclude:[],groups:[]}});
      throw Error('Unknown '+p.action);
    }
    if(u.pathname.startsWith('/api/')){
      const data={'/api/auth/status':{required:true,authenticated:true},'/api/status':{collection:{}},'/api/translation/status':{enabled:false},'/api/watch-events':{events:[],counts:{}}};
      return r.fulfill({json:data[u.pathname]??[]});
    }
    const file=path.join(dist,u.pathname==='/acheng/'?'index.html':path.basename(u.pathname));
    return fs.existsSync(file)?r.fulfill({path:file}):r.fulfill({status:404});
  });
  await page.goto('http://topic.test/acheng/?section=topic-monitor',{waitUntil:'networkidle'});
  const q=page.getByLabel('自由题材');
  const tm=page.locator('#topic-monitor');
  assert.equal(await q.inputValue(),'');
  assert.equal(await page.locator('.ticker-board').isVisible(),false);
  const action=k=>tm.locator('[data-tm="'+k+'"]:visible').first();
  const history=async i=>{
    await page.locator('[data-tm="history"]:visible').first().click();
    await tm.locator('dialog [data-tm="load"]').nth(i).click();
    await tm.locator('.tm-cards').waitFor();
    assert.equal(await q.inputValue(),jobs[i].cfg.q);
  };
  await history(0);
  const shot=async name=>{
    const overflow=await page.evaluate(()=>document.documentElement.scrollWidth);
    assert.equal(overflow,width);
    if(width!==320) await page.screenshot({path:path.join(out,name+'-'+width+'.png')});
  };
  await shot('news');
  await page.reload({waitUntil:'networkidle'});
  await tm.locator('.tm-cards').waitFor();
  assert.equal(await q.inputValue(),jobs[0].cfg.q);
  await action('focus').click();
  assert.equal(await tm.locator('[data-fold="reports"][open]').count(),1);
  await action('platforms').click();
  await tm.locator('dialog').getByText('小红书热榜').waitFor();
  await action('close').click();
  await q.fill(jobs[0].cfg.q);await q.press('Enter');
  await page.waitForTimeout(60);
  await q.fill(jobs[1].cfg.q);await q.press('Enter');
  await page.waitForTimeout(550);
  assert.equal(await q.inputValue(),jobs[1].cfg.q);
  assert.equal(await tm.locator('.tm-cards strong').first().textContent(),jobs[1].news.total+'篇');
  assert(requestCount===2);
  await history(1);
  await tm.locator('[data-tm="tab"][data-key="dy"]').click();
  assert.equal(await q.inputValue(),jobs[1].cfg.q);
  assert.equal(await tm.locator('.tm-cards strong').nth(1).textContent(),'—');
  await shot('blogger');
  await action('focus').click();
  await tm.getByText('单人查看').waitFor();
  await action('authors').click();
  await tm.locator('textarea').fill('A1,同名\nB2,同名');
  await action('close').click();
  await history(2);
  await tm.locator('[data-tm="tab"][data-key="news"]').click();
  await tm.getByText('平台通道 · 单独计量').waitFor();
  await tm.getByText('平台通道 · 单独计量').evaluate(e=>e.scrollIntoView({block:'start'}));
  await shot('platforms');
  await action('plan').click();
  await tm.locator('dialog input[name="aliases"]').waitFor();
  await action('close').click();
  assert.deepEqual(errors,[]);
  console.log('topic browser OK',width);
  await page.close();
 }
 }finally{await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1});

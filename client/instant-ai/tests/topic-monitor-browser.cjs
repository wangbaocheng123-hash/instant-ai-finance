/* Run with built dist, isolated actual0..2.json and a channels.json check including the NVIDIA feed. */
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
  let requestCount=0, saved;
  const latest={id:'test-id',q:jobs[0].cfg.q,job:jobs[0].id,active:true,scope:'search',mode:'news',minutes:60,state:'done',
    due:1798295000,end:1798291400,news:{total:2,ok:2,cached:0,hits:0}};
  const channels=JSON.parse(fs.readFileSync(path.join(out,'channels.json'),'utf8'));
  await page.route('http://topic.test/**',async r=>{
    const u=new URL(r.request().url());
    if(u.pathname==='/api/topics'){
      const p=r.request().postDataJSON();
      if(p.action==='watch_status')return r.fulfill({json:{now:1798292345,watches:saved?[saved,latest]:[latest]}});
      if(p.action==='watch'){
        assert.equal(p.q,'黄金');
        assert.equal(p.mode,'dy');
        assert.equal(p.price,true);
        assert.equal(p.authors.length,1);
        saved={...latest,mode:'dy',id:'gold',q:'黄金',job:jobs[1].id,news:null,dy:{total:1,complete:0,online:false}};
        return r.fulfill({json:{...jobs[1],watch:'gold',cfg:{...jobs[1].cfg,q:p.q,mode:p.mode,price:true}}});
      }
      if(p.action==='channels')return r.fulfill({json:channels});
      if(p.action==='channel_feed'){
        const row=channels.items.find(i=>i.id===p.id);
        assert.equal(row.name,channels.feeds[p.id]);
        return r.fulfill({json:{id:p.id}});
      }
      if(p.action==='channel_save'){
        const id=p.platform+':'+p.account;
        channels.items.push({id,name:p.label,platform:p.platform,account:p.account,saved:true,probe:true,state:'idle',group:'平台账号',note:'等待检测'});
        return r.fulfill({json:{id}});
      }
      if(p.action==='channel_check'){
        Object.assign(channels.items.find(i=>i.id===p.id),{state:'ok',note:'检测成功',success:channels.now});
        return r.fulfill({json:{id:p.id}});
      }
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
  await page.locator('[data-target="robot-monitor"][aria-current="page"]').first().waitFor({state:'attached'});
  assert.equal(await page.locator('[data-target="topic-monitor"]').count(),0);
  const q=page.getByLabel('自由题材');
  const tm=page.locator('#topic-monitor');
  assert.equal(await q.inputValue(),'');
  assert.equal(await page.locator('.ticker-board').isVisible(),false);
  const action=k=>tm.locator('[data-tm="'+k+'"]:visible').first();
  const history=async i=>{
    await page.locator('[data-tm="history"]:visible').first().click();
    await tm.locator('dialog [data-tm="load"]').nth(i).click();
    if(jobs[i].cfg.scope==='platform'){
      await tm.getByText('平台通道 · 单独计量').waitFor();
    }else{
      await tm.locator('.tm-cards').waitFor();
    }
    assert.equal(await q.inputValue(),jobs[i].cfg.q);
  };
  const shot=async name=>{
    const overflow=await page.evaluate(()=>document.documentElement.scrollWidth);
    assert.equal(overflow,width);
    if(width!==320) await page.screenshot({path:path.join(out,name+'-'+width+'.png')});
  };
  const ch=tm.locator('.ch-panel');
  await ch.getByText('谷歌新闻',{exact:true}).waitFor();
  await ch.getByText('抖音热榜',{exact:true}).waitFor();
  await shot('channels');
  assert(await ch.evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  await ch.locator('[data-ch=filter][data-id="异常"]').click();
  await ch.getByText('上游限流',{exact:true}).waitFor();
  await ch.locator('[data-ch=add]').click();
  await ch.getByLabel('公开新闻订阅',{exact:true}).selectOption('nvidia-blog');
  await ch.getByText('保存渠道',{exact:true}).click();
  await ch.locator('.ch-picked').getByText('NVIDIA 官方博客',{exact:true}).waitFor();
  await ch.locator('[data-ch=add]').click();
  await ch.getByLabel('新增渠道类型').selectOption('youtube');
  await ch.getByLabel('公开账号 ID').fill('UC'+'a'.repeat(22));
  await ch.getByLabel('显示名称').fill('独立测试号');
  await ch.getByText('保存渠道',{exact:true}).click();
  const added=ch.locator('.ch-picked');
  await added.getByText('独立测试号',{exact:true}).waitFor();
  await added.getByText('立即检测').click();
  await added.getByText('传输成功').waitFor();
  await added.getByText('用于查询').click();
  assert.equal(requestCount,0);
  await history(0);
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
  assert.equal(await tm.locator('.tm-cards strong').first().textContent(),jobs[1].news?.total==null?'—':jobs[1].news.total+'篇');
  assert(requestCount===2);
  await history(1);
  await tm.locator('[data-tm="tab"][data-key="dy"]').click();
  assert.equal(await q.inputValue(),jobs[1].cfg.q);
  assert.equal(await tm.locator('.tm-cards strong').nth(1).textContent(),'—');
  await shot('blogger');
  if(jobs[1].dy?.complete){
    await action('focus').click();
    await tm.getByText('单人查看').waitFor();
  }else{
    await tm.getByText('此指标暂无可比数据').waitFor();
    await tm.getByText('逐人核对作品、原文和观点变化').click();
    await tm.getByText(jobs[1].cfg.authors[0].name+' · '+jobs[1].cfg.authors[0].id,{exact:true}).waitFor();
  }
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
  // Closing the inline tools removes the old deep link without modifying saved watches.
  assert.ok(new URL(page.url()).searchParams.has('query'));
  await page.getByRole('button',{name:'返回舆情'}).click();
  assert.equal(new URL(page.url()).searchParams.has('query'),false);
  assert.equal(await tm.isVisible(),false);
  // Topic status stays available even if the robot chart did not load.
  await page.locator('.rw-item[data-watch="test-id"]').click();
  await page.waitForFunction(id=>new URL(location.href).searchParams.get('query')===id,jobs[0].id);
  assert.equal(requestCount,2);
  await q.fill('抖音博主情绪对黄金看空还是看热监测');
  await action('sentiment').click();
  await tm.locator('textarea').fill('TEST1,测试博主');
  await action('apply-group').click();
  assert.equal(await q.inputValue(),'黄金');
  await action('watch').click();
  await tm.locator("dialog [data-tm=subscribe]").first().waitFor();
  assert.equal(await tm.locator('dialog [data-tm=subscribe]').count(),1);
  await action('subscribe').click();
  await tm.locator('.tm-watch-strip [data-watch="gold"]').waitFor();
  await q.fill('机器人新草稿');
  assert.match(await tm.locator('.tm-watch-strip').textContent(),/黄金.*抖音博主情绪.*等待连接/);
  assert.doesNotMatch(await tm.locator('.tm-watch-strip').textContent(),/新草稿/);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
  assert.deepEqual(errors,[]);
  console.log('topic browser OK',width);
  await page.close();
 }
 }finally{await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1});

/* All source and owner responses are synthetic. The built application is real. */
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const { chromium } = require('playwright');

function gptSnapshot(query) {
  const days = Number(query.get('days'));
  const target = '2026-12-25';
  const day = query.get('day') || target;
  const gap = '缺少完整、可比的固定样本';
  const history = [5,4,6,7,4,3,5,6,5,7,9,8,6,4,5,4,6,8,7,5].map((news,index)=>{
    const date = new Date(Date.parse('2026-11-26')+index*86400000).toISOString().slice(0,10);
    return [date,news,Math.ceil(news/2),news*25];
  });
  // The last week includes a measured zero, a report without counts and a missing day.
  const points = [
    ...history,
    ['2026-12-19',4,1,null], ['2026-12-20',0,0,null], ['2026-12-21',null,null,null],
    ['2026-12-22',2,1,null], ['2026-12-23',1,1,null], ['2026-12-25',3,2,null],
  ].filter(([date])=>Date.parse(target)-Date.parse(date)<days*86400000)
    .map(([day,news_count,event_count,heat])=>({
      day,news_count,event_count,heat,heat_reason:heat===null?gap:null,state:heat===null?'partial':'complete',
      revision:1,received:new Date(Date.parse(day)+86400000+15*60000).toISOString(),
    }));
  const focus = points.find(point=>point.day===day);
  const latest = points.at(-1);
  const empty = {value:null,reason:gap};
  const delivered = {state:'delivered',updated:latest.received,message:null};
  const sources = Array.from({length:focus?.news_count||0},(_,i)=>({
    id:'s'+i,title:`调研出处 ${day} · ${i+1}`,url:`https://example.com/gpt/${day}/${i+1}`,
    published_at:day+'T01:00:00Z',kind:'news',
  }));
  return {
    day,days,target,target_status:delivered,status:focus?{...delivered,updated:focus.received}:{state:'missing',updated:null,message:null},
    schedule:{state:'managed_in_chatgpt',next:null},points,
    latest:{day:latest.day,revision:latest.revision,received:latest.received},
    revision:focus?.revision??null,current_revision:focus?.revision??0,
    versions:focus?[{revision:focus.revision,received:focus.received,state:focus.state}]:[],
    selected:focus?{
      scope:{state:focus.state,sample:'测试样本',method:'逐条核对',regions:['全球'],languages:['中文'],confidence:'合成数据'},
      gaps:[],sources,external_stats:[],
      events:Array.from({length:focus.event_count||0},(_,i)=>({
        id:'e'+i,title:'测试事件'+i,kind:'technology',status:'announced',summary:'测试摘要',source_ids:['s'+i],
      })),
    }:null,
    metrics:focus?{
      news_count:focus.news_count,event_count:focus.event_count,heat:{value:focus.heat,reason:focus.heat_reason},
      observed_count:focus.news_count===null?null:10,sample_count:focus.heat===null?null:10,
      share:focus.heat===null?null:focus.news_count*10,share_reason:focus.heat_reason,
      count_reason:focus.news_count===null?'没有可追溯样本':null,day_change:empty,week_change:empty,
      tones:null,categories:[],companies:[],
    }:null,
    cross:null,cross_unavailable:false,
  };
}

async function checkGptTrend(page,width) {
  const chart=page.locator('.robot-gpt-chart');
  const plot=chart.locator('svg.robot-gpt-plot');
  const counts=chart.getByRole('button',{name:'报道与事件',exact:true});
  const heat=chart.getByRole('button',{name:'相对热度',exact:true});
  const point=day=>plot.locator(`g[data-day="${day}"][role=button]`);
  const series=key=>plot.locator(`circle[data-series="${key}"]`);
  const range=page.getByLabel('GPT 历史范围');
  const capture=async mode=>{
    await page.mouse.move(0,0);
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
    assert.ok(await chart.evaluate(node=>node.scrollWidth<=node.clientWidth));
    if(process.env.ROBOT_TREND_SHOTS) await chart.screenshot({
      path:path.join(process.env.ROBOT_TREND_SHOTS,`robot-gpt-${width}-${mode}.png`),
    });
  };
  await chart.getByRole('heading',{name:/^GPT 调研趋势/}).waitFor();
  await plot.waitFor();
  await series('event_count').first().waitFor({state:'attached'});
  assert.equal(await counts.getAttribute('aria-pressed'),'true');
  assert.equal(await range.inputValue(),'30');
  for(const key of ['news_count','event_count']){
    assert.equal(await series(key).count(),25);
    assert.equal(await point('2026-12-20').locator(`circle[data-series="${key}"]`).count(),1);
    assert.equal(await plot.locator(`path[data-series="${key}"]`).count(),3,'Missing days must break the line');
  }
  assert.match(await point('2026-12-20').getAttribute('aria-label'),/0篇.*0件/);
  assert.match(await point('2026-12-21').getAttribute('aria-label'),/—篇.*—件/);
  assert.equal(await point('2026-12-21').locator('circle[data-series]').count(),0);
  assert.equal(await point('2026-12-24').count(),0);
  await capture('counts');
  await heat.click();
  await series('heat').first().waitFor({state:'attached'});
  assert.equal(await heat.getAttribute('aria-pressed'),'true');
  assert.equal(await series('heat').count(),20);
  assert.equal(await series('news_count').count(),0);
  assert.equal(await series('event_count').count(),0);
  await capture('heat');
  await range.selectOption('7');
  await series('heat').first().waitFor({state:'detached'});
  assert.match(await chart.locator('.robot-gpt-empty').textContent(),/28/);
  await counts.click();
  await series('event_count').first().waitFor({state:'attached'});
  assert.equal(await series('news_count').count(),5);
  assert.equal(await series('event_count').count(),5);
  // Value labels must retain their series colors under the production style policy.
  const inks = await point('2026-12-22').evaluate(node=>Array.from(node.querySelectorAll('.robot-gpt-value'),
    label=>getComputedStyle(label).fill));
  assert.deepEqual(inks,['rgb(36, 95, 213)','rgb(0, 131, 119)']);
  await point('2026-12-23').click();
  await page.waitForFunction(()=>document.querySelector('[aria-label="查看报告日期"]')?.value==='2026-12-23');
  await chart.getByRole('button',{name:'查看 12/23 日报与出处 →'}).click();
  assert.ok(await page.locator('.robot-gpt').evaluate(node=>node===document.activeElement));
  const report=page.locator('.robot-gpt-report');
  await report.getByText(/追溯报告来源/).click();
  const source=report.getByRole('link',{name:'调研出处 2026-12-23 · 1'});
  await source.waitFor();
  assert.equal(await source.getAttribute('href'),'https://example.com/gpt/2026-12-23/1');
  await point('2026-12-21').press('ArrowLeft');
  assert.ok(await point('2026-12-20').evaluate(node=>node===document.activeElement));
  await page.keyboard.press('Enter');
  await page.waitForFunction(()=>document.querySelector('[aria-label="查看报告日期"]')?.value==='2026-12-20');
  assert.equal(await report.locator('.robot-card strong').first().textContent(),'0');
  await page.mouse.move(0,0);
  assert.equal(await plot.locator('g.is-highlighted').count(),1);
  assert.equal(await plot.locator('g.is-highlighted').getAttribute('data-day'),'2026-12-20');
}

async function main() {
  const dist = process.argv[2];
  const browser = await chromium.launch({headless:true});
  try {
    for (const width of [390,1280]) {
      const page = await browser.newPage({viewport:{width,height:900},serviceWorkers:'block'});
      const errors = [];
      const apiRequests = [];
      let opinionError=false,newsError=false;
      let statusError=false, channelError=false, recovered=false;
      let selectedRange = null;
      let selectedReport = null;
      let saved = null;
      page.on('pageerror',e=>errors.push(e.message));
      const point = {day:'2026-12-26',scope:'fixed',state:'live',sample:'fixed-v1',version:1,
        raw:3,effective:2,events:1,spread:3,denominator:23,share:8.7,heat:null,positive:1,negative:0,neutral:1,risk:0,
        commercial_claims:0,verified_releases:0,preprints:0,expectations:0,
        categories:{'人形机器人':2},companies:Object.fromEntries(Array.from({length:13},(_,i)=>['样本公司'+(i+1),1])),regions:{'美国':2}};
      const evidence = {title:'合成证据与测试链接',url:'https://www.example.com/synthetic',
        published:'2026-12-26T01:00:00Z',seen:'2026-12-26T01:08:00Z',name:'示例来源',stage:'reported',version:1};
      const activity = [
        {day:'2026-12-24',value:null,state:'missing',news_share:4,news_count:1,news_total:25,platform_share:null,platform_count:0,platform_total:2},
        {day:'2026-12-25',value:3.28,state:'partial',news_share:2,news_count:1,news_total:50,platform_share:4.56,platform_count:1,platform_total:2},
        {day:'2026-12-26',value:6.85,state:'live',news_share:8.7,news_count:2,news_total:23,platform_share:5,platform_count:2,platform_total:2},
      ];
      const platformSources = [
        {key:'baidu-top',name:'百度热搜',label:'百度热搜',url:'https://example.com/b',kind:'hotlist',scope:'公开热搜'},
        {key:'toutiao-top',name:'今日头条',label:'今日头条',url:'https://example.com/t',kind:'hotlist',scope:'公开热榜'},
        {key:'douyin_hot',name:'抖音热榜 · 第三方快照',label:'抖音热榜',url:'https://example.com/d',kind:'hotlist',
          scope:'公开热榜',composite:true,composite_from:'2026-12-26'},
        {key:'hn-top',name:'Hacker News',label:'Hacker News',url:'https://example.com/hn',kind:'hotlist',scope:'公开科技榜'},
        {key:'github-trending',name:'GitHub Trending',label:'GitHub Trending',url:'https://example.com/github',kind:'popular-list',scope:'公开仓库榜'},
      ];
      await page.route('http://robots.test/**',async route=>{
        const url = new URL(route.request().url());
        if (url.pathname.startsWith('/api/')) apiRequests.push(url.pathname + url.search);
        const state = {required:true,authenticated:true};
        if (url.pathname === '/api/auth/status') return route.fulfill({json:state});
        if (url.pathname === '/api/topics') {
          if(route.request().postDataJSON().action==='channels'){
            if(channelError)return route.fulfill({status:503,json:{error:'unavailable'}});
            return route.fulfill({json:{now:1798272000,events:[],items:[
              {id:'robot:baidu-top',name:'百度热搜',group:'机器人',state:'ok',note:'读取成功',success:1798271800},
              {id:'douyin_hot',name:'抖音热榜',group:'公开热榜',state:recovered?'ok':'limited',note:'最近检查 <img src=x>',success:1798271640,attempted:1798271990,due:1798272500},
              {id:'social:instagram',name:'Instagram',group:'社交平台',state:'auth',note:'仅有引用'},
              {id:'direct:douyin',name:'抖音直连',group:'社交平台',state:'setup',note:'待接入'},
              {id:'wire:test',name:'停用渠道',group:'财经定时',state:'paused',note:'已停用'},
              {id:'google',name:'谷歌新闻',group:'新闻检索',state:'ok',note:'最近检查通过'},
            ]}});
          }
          if(route.request().postDataJSON().action==='catalog')return route.fulfill({json:{history:[],watches:[],authors:[],groups:[]}});
          assert.equal(route.request().postDataJSON().action,'watch_status');
          if(statusError)return route.fulfill({status:503,json:{error:'unavailable'}});
          const now=1798272000;
          return route.fulfill({json:{now,watches:[
            {id:'1',q:'机器人',mode:'news',scope:'search',active:true,minutes:30,due:now+300,end:now-1500,job:'a',state:'done',
             news:{total:2,ok:2,cached:0,hits:4}},
            {id:'2',q:'黄金',mode:'dy',price:true,active:true,minutes:15,due:now+120,end:now-780,job:'b',state:'done',
             dy:{online:false,complete:1,total:2}},
            {id:'3',q:'<img src=x>',mode:'both',active:false,minutes:60,job:null},
          ]}});
        }
        if (url.pathname === '/api/robots') {
          selectedRange = url.searchParams.get('days');
          return route.fulfill({json:{state:'ok',today:'2026-12-26',last_tick:'2026-12-26T07:35:00Z',fixed_version:'fixed-v1',
            fixed_sources:['fixed-0'],version:1,rules:{anchors:[],categories:{},warning:150},growth:{1:null,7:null},
            fund:[{day:'2026-12-25',nav:1.1245,nav_change:-0.95}],series:{fixed:[point],expanded:[point]},
            today_points:{fixed:point,expanded:point,professional:{...point,effective:79},search:{...point,effective:1}},activity,platform_sources:platformSources,
            opinion:{platforms:[{key:'forum',name:'测试社区',url:'https://example.com/forum',scope:'公开讨论'}],
              days:[{source:'forum',day:'2026-12-26',state:'live',observed:'2026-12-26T07:30:00Z',posts:1,replies:0}]},
            hot_platforms:[{src:'douyin_hot',kind:'hotlist',day:'2026-12-26',samples:2,slots:40,topics:1,observations:2,
              checks:1,hours:1,score:.5,best_rank:2,last_sample:'2026-12-26T15:35:00'}],
            highlights:[],external:[],hotlist:[],hot_details:[],sources:[{key:'gdelt', name:'GDELT 索引',
              url:'https://www.example.com/index',channel:'database',cohort:'external',error:'HTTP 429',state:'error'}]}});
        }
        if (url.pathname === '/api/robots/gpt') {
          assert.equal(route.request().method(),'GET');
          selectedReport = url.searchParams.get('day');
          return route.fulfill({json:gptSnapshot(url.searchParams)});
        }
        if (url.pathname === '/api/robots/opinion/evidence') {
          if(opinionError)return route.fulfill({status:503,json:{error:'unavailable'}});
          const day=url.searchParams.get('day');
          return route.fulfill({json:{day,discussion:[],
            post_counts:[{name:'测试平台',total:12}],
            posts:[{name:'测试平台',url:'https://example.com/post',title:'测试帖子',published:day+'T01:08:00Z'}],
            references:[{name:'外部平台',url:'https://example.com/source',citing_title:'仅作引用',citing_url:'https://example.com/quote'}],
            ranked:day!=='2026-12-26'?[]:[
            {src:'douyin_hot',kind:'hotlist',title:'测试机器人话题',name:'抖音热榜',hours:1,best_rank:2,
             peak_heat:123456,url:'https://www.douyin.com/hot/12345'}]}});
        }
        if (url.pathname === '/api/robots/evidence') {
          if(newsError)return route.fulfill({status:503,json:{error:'unavailable'}});
          assert.ok(['2026-12-25','2026-12-26'].includes(url.searchParams.get('day')));
          const offset=Number(url.searchParams.get('offset'));
          const cohort=url.searchParams.get('cohort')||'all';
          if(url.searchParams.get('day')==='2026-12-25'){
            const items=cohort==='all'?[evidence]:[];
            return route.fulfill({json:{items,total:items.length,offset}});
          }
          const entries=(group,label,n)=>Array.from({length:n},(_,index)=>({
            ...evidence,title:label+(index+1),cohort:group,src:group,name:label,
          }));
          const professional=entries('professional','研究资料',81);
          const search=entries('search','检索结果',2);
          const fixed=entries('fixed','固定来源',1);
          const expanded=[...entries('expanded','扩展报道',80),...fixed];
          const all=[...professional,...search,...expanded];
          const rows={fixed,expanded,professional,search,all}[cohort];
          assert.ok(rows);
          return route.fulfill({json:{items:rows.slice(offset,offset+80),total:rows.length,offset,
            counts:{fixed:1,expanded:81,professional:81,search:2}}});
        }
        if (url.pathname === '/api/robots/rules') {
          assert.equal(route.request().method(),'POST');
          saved = route.request().postDataJSON();
          return route.fulfill({json:{version:2,effective:'2026-12-27'}});
        }
        if (url.pathname === '/api/status') return route.fulfill({json:{collection:{running:false}}});
        if (url.pathname === '/api/translation/status') return route.fulfill({json:{enabled:false}});
        if (url.pathname === '/api/watch-events') return route.fulfill({json:{events:[],counts:{},sync:null}});
        if (url.pathname === '/api/model-mr/status' || url.pathname === '/api/blogger-library/status') {
          return route.fulfill({json:{available:false,message:'测试资料暂不可用'}});
        }
        if (url.pathname.startsWith('/api/')) return route.fulfill({json:[]});
        const appEntry = url.pathname === '/' || url.pathname === '/acheng/';
        const file = path.join(dist,appEntry ? 'index.html' : path.basename(url.pathname));
        return fs.existsSync(file) ? route.fulfill({path:file}) : route.fulfill({status:404});
      });
      await page.goto('http://robots.test/acheng/?mobile-preview=1');
      const entry = page.locator(`${width === 390 ? '.mobile-dock' : '#sectionNav'} [data-target="robot-monitor"]`);
      await entry.click();
      assert.equal(new URL(page.url()).pathname,'/acheng/');
      assert.equal(new URL(page.url()).searchParams.get('section'),'robot-monitor');
      assert.equal(new URL(page.url()).searchParams.get('mobile-preview'),'1');
      await page.getByText('固定新闻原始条目').waitFor();
      assert.match(await page.locator('.robot-card').filter({hasText:'专业与科研'}).textContent(),/79/);
      await page.locator('.robot-ranked summary').click();
      await page.locator('.robot-ranked').getByText('样本公司13 · 1').waitFor();
      assert.equal(selectedRange,'30');
      await page.getByRole('img',{name:'机器人产业综合热度曲线，单位分'}).waitFor();
      assert.equal(await page.locator('.robot-activity-score').textContent(),'6.85 / 100');
      const dayPanel=page.locator('.ro-day');
      assert.equal(await dayPanel.count(),1);
      assert.equal(await page.getByText(/采集管理 · 新闻、博主与持续监测|分渠道舆情与出处/).count(),0);
      assert.equal(await dayPanel.locator('#topic-monitor').isVisible(),false);
      assert.equal(await page.locator('.translate-button').isVisible(),false);
      await page.locator('#headlineNotice').evaluate(el=>el.classList.remove('hidden'));
      assert.equal(await page.locator('#headlineNotice').isVisible(),false);
      assert.match(await page.locator('.ro-flow').textContent(),/固定新闻 2 \/ 23.*平台覆盖 2 \/ 2.*扩展新闻 2.*15:35 北京时间/s);
      await dayPanel.getByRole('button',{name:'平台趋势'}).click();
      const trends=dayPanel.locator('.robot-opinion');
      await trends.locator('canvas').waitFor();
      assert.equal(await trends.locator('canvas').count(),1);
      assert.equal(await trends.locator('.robot-opinion-legend').getByText('黑客新闻科技热榜',{exact:true}).count(),1);
      assert.equal(await trends.locator('.robot-opinion-legend').getByText('GitHub Trending',{exact:true}).count(),0);
      await trends.getByLabel('平台趋势来源').selectOption('douyin_hot');
      assert.equal(await trends.locator('.robot-opinion-legend span').count(),1);
      await trends.getByLabel('平台趋势指标').selectOption('8');
      await trends.getByRole('img',{name:/主帖与提问/}).evaluate(canvas=>{
        canvas.dispatchEvent(new MouseEvent('click',{clientX:canvas.getBoundingClientRect().right-1}));
      });
      await dayPanel.locator('[data-tab="2"][aria-pressed=true]').waitFor();
      await dayPanel.getByRole('link',{name:/测试帖子/}).waitFor();
      assert.match(await dayPanel.locator('.ro-sources').textContent(),/共 12 条，列出 1 条出处/);
      assert.equal(await dayPanel.getByRole('link',{name:/引用出处/}).getAttribute('href'),'https://example.com/quote');
      await dayPanel.locator('[data-open="query"]').click();
      await dayPanel.locator('.tm-search').waitFor();
      assert.equal(await dayPanel.locator('.ro-tabs').isVisible(),false);
      await dayPanel.getByRole('button',{name:'返回舆情'}).click();
      await dayPanel.locator('[data-tab="2"][aria-pressed=true]').waitFor();
      assert.equal(await dayPanel.locator('.tm-search').isVisible(),false);
      await dayPanel.locator('[data-tab="5"]').click();
      assert.equal(apiRequests.filter(r=>r.startsWith('/api/robots/opinion/evidence')).length,1);
      const health=page.locator('.rc');
      const channel=id=>health.locator('[data-channel="'+id+'"]');
      await channel('douyin_hot').waitFor();
      assert.match(await channel('social:instagram').textContent(),/待授权/);
      assert.match(await channel('google').textContent(),/上次成功/);
      assert.match(await channel('direct:douyin').textContent(),/待接入/);
      assert.match(await page.locator('.ro-douyin .rc-tag').textContent(),/上游限流/);
      await channel('douyin_hot').click();
      assert.match(await health.locator('.rc-detail').textContent(),/最近检查.*最近成功.*预计重试/s);
      assert.equal(await health.locator('img').count(),0);
      channelError=true;
      await health.locator('.rc-clock button').click();
      await health.locator('.rc-error').first().waitFor();
      await health.getByText(/读取失败/).waitFor();
      assert.equal(await health.locator('.good').count(),0);
      assert.equal(await page.locator('.ro-douyin .rc-tag').textContent(),'状态待核');
      channelError=false;
      recovered=true;
      await health.locator('.rc-clock button').click();
      await channel('douyin_hot').locator('.good').waitFor();
      assert.equal(await channel('douyin_hot').getAttribute('aria-pressed'),'true');
      await health.locator('[data-filter="已停用"]').click();
      assert.equal(await health.locator('.rc-list button').count(),1);
      assert.match(await channel('wire:test').textContent(),/已停用/);
      await health.getByLabel('查找平台或渠道').fill('insta');
      assert.equal(await health.locator('.rc-list button').count(),1);
      await health.locator('[data-filter="常用"]').click();
      const dy=page.locator('.ro-douyin');
      assert.deepEqual((await page.locator('.ro-sources .ro-row b').allTextContents()).slice(2,5),['百度热搜','今日头条','抖音热榜']);
      assert.match(await dy.locator('summary').textContent(),/2 \/ 40.*5%/s);
      await dy.locator('summary').click();
      await dy.getByText(/榜单峰值 123,456/).waitFor({timeout:4000});
      assert.match(await dy.textContent(),/最近一期 15:35.*采到 2 期.*1 个小时段/s);
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
      opinionError=newsError=true;
      await page.locator('.ro-canvas canvas').press('ArrowLeft');
      const retry=dayPanel.getByRole('button',{name:'重试读取出处'});
      const retryNews=dayPanel.getByRole('button',{name:'重试读取新闻'});
      await retry.waitFor();
      await retryNews.waitFor();
      opinionError=false;
      await retry.click();
      await retry.waitFor({state:'detached'});
      newsError=false;
      await retryNews.click();
      await retryNews.waitFor({state:'detached'});
      assert.match(await dy.locator('summary').textContent(),/缺采/);
      assert.doesNotMatch(await page.locator('.ro-flow').textContent(),/最近汇总|15:35/);
      assert.equal(await page.locator('.ro-row .rc-tag').count(),0);
      assert.match(await dy.textContent(),/未纳入综合热度/);
      assert.doesNotMatch(await dy.textContent(),/15:35|123,456/);
      assert.equal(await page.locator('.ro-fund,.ro-quote,.ro-watch img').count(),0);
      const watchItems=page.locator('.rw-item');
      await watchItems.nth(2).waitFor();
      assert.match(await watchItems.nth(0).textContent(),/机器人.*等待下轮.*新闻搜索监测中.*近 24 小时相关 4 篇.*下次/s);
      assert.match(await watchItems.nth(1).textContent(),/黄金.*等待连接.*看多 .*看空.*1.2 位已查完.*采集器未连接/s);
      assert.match(await watchItems.nth(2).textContent(),/已暂停/);
      assert.doesNotMatch(await watchItems.nth(2).textContent(),/下次/);
      assert.match(await page.locator('.ro-day > .ro-top h3').textContent(),/12\/25/);
      await dayPanel.locator('[data-open="channels"]').click();
      await dayPanel.locator('.ch-main').waitFor();
      await dayPanel.getByRole('button',{name:'返回舆情'}).click();
      assert.match(await page.locator('.ro-day > .ro-top h3').textContent(),/12\/25/);
      await page.locator('.ro-canvas canvas').press('ArrowRight');
      await page.locator('.ro-metrics [data-metric="2"]').click();
      assert.match(await dy.locator('summary').textContent(),/1 个/);
      await page.locator('.ro-metrics [data-metric="1"]').click();
      await page.locator('.ro-tabs [data-tab="1"][aria-pressed="true"]').waitFor();
      const articles=dayPanel.locator('.ro-links');
      await articles.getByText('出处 1–80 / 81 条').waitFor();
      assert.equal(await articles.locator('article').count(),80);
      assert.equal(await articles.getByRole('link',{name:/研究资料/}).count(),0);
      await articles.getByRole('button',{name:'下一页'}).click();
      await articles.getByRole('link',{name:/固定来源1/}).waitFor();
      assert.equal(await articles.locator('article').count(),1);
      const history=page.locator('.robot-section').filter({hasText:'历史趋势与来源追溯'});
      await history.getByRole('link',{name:'研究资料1',exact:true}).waitFor();
      await history.getByRole('button',{name:'下一页'}).click();
      await history.getByRole('link',{name:'研究资料81',exact:true}).waitFor();
      assert.equal(await articles.locator('article').count(),1);
      await dayPanel.getByRole('button',{name:'专业与科研 81'}).click();
      await articles.getByRole('link',{name:/研究资料1 /}).waitFor();
      await dayPanel.getByRole('button',{name:'检索线索 2'}).click();
      await articles.getByRole('link',{name:/检索结果2/}).waitFor();
      assert.equal(await articles.locator('article').count(),2);
      await dayPanel.getByRole('button',{name:'扩展新闻 81'}).click();
      await articles.getByText('出处 81–81 / 81 条').waitFor();
      await articles.getByRole('button',{name:'上一页'}).click();
      await articles.getByRole('link',{name:/扩展报道1 /}).waitFor();
      await page.locator('.ro-metrics [data-metric="0"]').click();
      await articles.getByRole('link',{name:/固定来源1/}).waitFor();
      assert.equal(await articles.getByRole('link',{name:/扩展报道/}).count(),0);
      const scheduled = page.getByRole('link',{name:'在 ChatGPT 查看定时和运行记录'});
      await scheduled.waitFor();
      assert.equal(await scheduled.getAttribute('href'),'https://chatgpt.com/scheduled');
      assert.equal(await page.locator('.robot-gpt-daily-table tbody tr').count(),3);
      await checkGptTrend(page,width);
      assert.equal(selectedRange,'30');
      await page.getByRole('button',{name:'查看 2026-12-24 的 GPT 日报和出处'}).click();
      await page.waitForFunction(()=>document.querySelector('[aria-label="查看报告日期"]')?.value==='2026-12-24');
      assert.equal(selectedReport,'2026-12-24');
      assert.equal(await page.locator('.robot-gpt-report').count(),0);
      await page.getByRole('button',{name:'7日',exact:true}).click();
      await page.getByRole('button',{name:'7日',exact:true,pressed:true}).waitFor();
      assert.equal(selectedRange,'7');
      const date = page.getByLabel('追溯日期（北京时间）');
      await date.fill('2026-12-25');
      await page.getByText('3.28 / 100',{exact:true}).waitFor();
      await page.getByRole('link',{name:'合成证据与测试链接'}).waitFor();
      assert.equal(await page.getByRole('link',{name:'合成证据与测试链接'}).getAttribute('href'),'https://www.example.com/synthetic');
      const refresh = page.getByRole('button',{name:'刷新本页',exact:true});
      await page.waitForLoadState('networkidle');
      apiRequests.length = 0;
      await Promise.all([
        page.waitForResponse(response=>new URL(response.url()).pathname==='/api/robots'),
        refresh.click(),
      ]);
      await refresh.waitFor();
      assert.equal(await date.inputValue(),'2026-12-25');
      assert.equal(selectedRange,'7');
      assert(apiRequests.every(request=>request.startsWith('/api/robots') || request==='/api/topics'), 'robot refresh read an unrelated section');
      await page.getByText('查看 1 个来源').click();
      assert.equal(await page.getByText(/HTTP 429/).count(),1);
      await page.getByText('当前分类规则 v1').click();
      await page.getByLabel('补充机器人关键词，每行一个').fill('LeRobot');
      await page.getByRole('button',{name:'保存新版本'}).click();
      await page.getByText('v2 已保存，2026-12-27 起生效。').waitFor();
      assert.deepEqual(saved,{anchors:['LeRobot'],categories:{},warning:150});

      await page.reload({waitUntil:'networkidle'});
      await page.getByRole('img',{name:'机器人产业综合热度曲线，单位分'}).waitFor();
      assert.equal(await entry.getAttribute('aria-current'),'page');
      assert.equal(await refresh.count(),1);
      statusError=true;
      await refresh.click();
      await page.locator('.rw-time.rw-error').waitFor({timeout:4000});
      assert.doesNotMatch(await page.locator('.rw-list').textContent(),/监测中|等待下轮/);
      statusError=false;
      await refresh.click();
      await page.locator('.rw-item.ok').first().waitFor({timeout:4000});
      const nav = page.locator('#sectionNav');
      const ids = await nav.locator('[data-target]').evaluateAll(buttons=>buttons.map(button=>button.dataset.target));
      assert.equal(ids.length,16);
      assert.ok(!ids.includes('topic-monitor'));
      for (const id of ids) {
        const board = nav.locator(`[data-target="${id}"]`);
        await board.click();
        assert.equal(await board.getAttribute('aria-current'),'page');
        assert.equal(new URL(page.url()).searchParams.get('section'),id==='global' ? null : id);
        assert.equal(await refresh.count(),1);
      }
      for (const [id, endpoint] of [
        ['china','/api/items'],
        ['watch-events','/api/watch-events'],
        ['model-mr','/api/model-mr/status'],
        ['blogger-library','/api/blogger-library/status'],
      ]) {
        await nav.locator(`[data-target="${id}"]`).click();
        await page.waitForLoadState('networkidle');
        apiRequests.length = 0;
        await Promise.all([
          page.waitForResponse(response=>new URL(response.url()).pathname===endpoint),
          refresh.click(),
        ]);
        await refresh.waitFor();
        assert(apiRequests.length>0 && apiRequests.every(request=>request.split('?')[0]===endpoint),
          `${id} refreshed unrelated endpoints: ${apiRequests}`);
        if (id === 'china') {
          assert.equal(await page.locator('.translate-button').isVisible(),true);
          assert.deepEqual(apiRequests.map(request=>new URL(request,page.url()).searchParams.get('topic')),['中国财经']);
        }
        assert.equal(new URL(page.url()).searchParams.get('section'),id);
      }
      await page.reload({waitUntil:'networkidle'});
      assert.equal(await nav.locator('[data-target="blogger-library"]').getAttribute('aria-current'),'page');
      await page.goto('http://robots.test/acheng/?section=unknown');
      await nav.locator('[data-target="global"][aria-current="page"]').waitFor();
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
      assert.deepEqual(errors,[]);
      console.log(`Current-section refresh, 16 navigation entries and robot monitoring passed at ${width}px`);
      await page.close();
    }
  } finally {
    await browser.close();
  }
}

main().catch(error=>{ console.error(error); process.exitCode=1; });

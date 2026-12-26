/* All source and owner responses are synthetic. The built application is real. */
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const { chromium } = require('playwright');

async function main() {
  const dist = process.argv[2];
  const browser = await chromium.launch({headless:true});
  try {
    for (const width of [390,1280]) {
      const page = await browser.newPage({viewport:{width,height:900},serviceWorkers:'block'});
      const errors = [];
      let selectedRange = null;
      let saved = null;
      page.on('pageerror',e=>errors.push(e.message));
      const point = {day:'2026-12-26',scope:'fixed',state:'live',sample:'fixed-v1',version:1,
        raw:3,effective:2,events:1,spread:3,denominator:23,share:8.7,heat:null,positive:1,negative:0,neutral:1,risk:0,
        commercial_claims:0,verified_releases:0,preprints:0,expectations:0,
        categories:{'人形机器人':2},companies:{'宇树科技':1},regions:{'美国':2}};
      const evidence = {title:'合成证据与测试链接',url:'https://www.example.com/synthetic',
        published:'2026-12-26T01:00:00Z',seen:'2026-12-26T01:08:00Z',name:'示例来源',stage:'reported',version:1};
      await page.route('http://robots.test/**',async route=>{
        const url = new URL(route.request().url());
        const state = {required:true,authenticated:true};
        if (url.pathname === '/api/auth/status') return route.fulfill({json:state});
        if (url.pathname === '/api/robots') {
          selectedRange = url.searchParams.get('days');
          return route.fulfill({json:{state:'ok',today:'2026-12-26',fixed_version:'fixed-v1',
            fixed_sources:['fixed-0'],version:1,rules:{anchors:[],categories:{},warning:150},growth:{1:null,7:null},
            series:{fixed:[point],expanded:[point]},today_points:{fixed:point,expanded:point},
            highlights:[],external:[],hotlist:[],hot_details:[],sources:[{key:'gdelt', name:'GDELT 索引',
              url:'https://www.example.com/index',channel:'database',cohort:'external',error:'HTTP 429',state:'error'}]}});
        }
        if (url.pathname === '/api/robots/evidence') {
          assert.equal(url.searchParams.get('day'),'2026-12-25');
          return route.fulfill({json:{items:[evidence],total:1,offset:0}});
        }
        if (url.pathname === '/api/robots/rules') {
          assert.equal(route.request().method(),'POST');
          saved = route.request().postDataJSON();
          return route.fulfill({json:{version:2,effective:'2026-12-27'}});
        }
        if (url.pathname === '/api/status') return route.fulfill({json:{collection:{running:false}}});
        if (url.pathname === '/api/translation/status') return route.fulfill({json:{enabled:false}});
        if (url.pathname === '/api/watch-events') return route.fulfill({json:{events:[],counts:{},sync:null}});
        if (url.pathname.startsWith('/api/')) return route.fulfill({json:[]});
        const file = path.join(dist,url.pathname === '/' ? 'index.html' : path.basename(url.pathname));
        return fs.existsSync(file) ? route.fulfill({path:file}) : route.fulfill({status:404});
      });
      await page.goto('http://robots.test/');
      const entry = page.locator(`${width === 390 ? '.mobile-dock' : '#sectionNav'} [data-target="robot-monitor"]`);
      await entry.click();
      await page.getByText('今日原始机器人条目').waitFor();
      assert.equal(selectedRange,'30');
      await page.getByRole('button',{name:'7日',exact:true}).click();
      await page.waitForFunction(()=>document.querySelector('.robot-controls [aria-pressed="true"]')?.textContent==='7日');
      assert.equal(selectedRange,'7');
      const date = page.getByLabel('追溯日期（北京时间）');
      await date.fill('2026-12-25');
      await page.getByRole('link',{name:'合成证据与测试链接'}).waitFor();
      assert.equal(await page.getByRole('link',{name:'合成证据与测试链接'}).getAttribute('href'),'https://www.example.com/synthetic');
      await page.getByText('查看 1 个来源').click();
      assert.equal(await page.getByText(/HTTP 429/).count(),1);
      await page.getByText('当前分类规则 v1').click();
      await page.getByLabel('补充机器人关键词，每行一个').fill('LeRobot');
      await page.getByRole('button',{name:'保存新版本'}).click();
      await page.getByText('v2 已保存，2026-12-27 起生效。').waitFor();
      assert.deepEqual(saved,{anchors:['LeRobot'],categories:{},warning:150});
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width);
      assert.deepEqual(errors,[]);
      console.log(`Robot monitor navigation, range, evidence, read failures and keyword editing passed at ${width}px`);
      await page.close();
    }
  } finally {
    await browser.close();
  }
}

main().catch(error=>{ console.error(error); process.exitCode=1; });

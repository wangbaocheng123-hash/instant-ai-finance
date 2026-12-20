/* Exercise the built app with local synthetic requests. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright');

async function main() {
  const dist = process.argv[2];
  const browser = await chromium.launch({ headless: true });
  try {
    const page = await browser.newPage({ viewport: { width: 390, height: 844 }, serviceWorkers: 'block' });
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    const counts = { model: 0, blogger: 0 };
    let bloggerCode = 503;
    await page.addInitScript(() => {
      window.artificiallyHidden = false;
      Object.defineProperty(document, 'visibilityState', { get: () => window.artificiallyHidden ? 'hidden' : 'visible' });
    });
    await page.route('http://library.test/**', async (route) => {
      const url = new URL(route.request().url());
      const json = (value) => route.fulfill({ json: value });
      const fail = (status) => route.fulfill({ status, headers: { 'Retry-After': '1' }, json: { error: 'server_overloaded' } });
      if (url.pathname === '/api/auth/status') return json({ required: true, authenticated: true });
      if (url.pathname === '/api/status') return fail(503); // News should not block either library.
      if (url.pathname === '/api/model-mr/status') {
        counts.model++;
        return counts.model <= 2 ? fail(503) : json({ available: true, counts: { works: 1 } });
      }
      if (url.pathname === '/api/model-mr/works') {
        const work = { id: 1, title: '合成模型先生作品', work_type: 'video', description: '',
          published_at: '2026-12-20T08:00:00+08:00', keywords: [], media_available: false };
        return json({ items: [work], count: 1, total: 1, offset: 0, has_more: false });
      }
      if (url.pathname.startsWith('/api/model-mr/')) return fail(503); // Optional reads may fail independently.
      if (url.pathname === '/api/blogger-library/status') {
        counts.blogger++;
        return bloggerCode ? fail(bloggerCode) : json({ available: true, counts: { creators: 1, works: 1 } });
      }
      if (url.pathname === '/api/blogger-library/creators') {
        return json({ items: [{ creator_id: '11111111-2222-4333-8444-555555555555', display_name: '合成博主', work_count: 1,
          status_counts: { works: 1 }, platform: 'douyin', latest_published_at: '2026-12-20' }] });
      }
      if (url.pathname === '/api/blogger-library/processing') return fail(503);
      if (url.pathname.startsWith('/api/')) return json([]);
      const file = path.join(dist, url.pathname === '/' ? 'index.html' : path.basename(url.pathname));
      return fs.existsSync(file) ? route.fulfill({ path: file }) : route.fulfill({ status: 404 });
    });

    await page.goto('http://library.test/');
    await page.locator('.mobile-dock [data-target="model-mr"]').waitFor();
    assert.deepEqual(counts, { model: 0, blogger: 0 });
    await page.locator('.mobile-dock [data-target="model-mr"]').click();
    await page.getByText('正在重新连接模型先生').waitFor();
    await page.getByRole('heading', { name: '合成模型先生作品' }).waitFor({ timeout: 8_000 });
    assert.deepEqual(counts, { model: 3, blogger: 0 });

    await page.locator('.mobile-dock [data-target="blogger-library"]').click();
    await page.getByText('正在重新连接博主资料').waitFor();
    await page.evaluate(() => {
      window.artificiallyHidden = true;
      document.dispatchEvent(new Event('visibilitychange'));
    });
    const pausedCount = counts.blogger;
    await page.waitForTimeout(1_250); // Wait past the first retry deadline.
    assert.equal(counts.blogger, pausedCount);
    bloggerCode = 0;
    await page.evaluate(() => {
      window.artificiallyHidden = false;
      window.dispatchEvent(new Event('online'));
    });
    await page.getByRole('heading', { name: '合成博主' }).waitFor();
    assert.equal(counts.blogger, pausedCount + 1);

    bloggerCode = 403;
    await page.evaluate(() => window.dispatchEvent(new Event('online')));
    await page.getByRole('button', { name: '重试博主资料连接' }).waitFor();
    assert.equal(await page.getByRole('heading', { name: '合成博主' }).count(), 1);
    bloggerCode = 0;
    await page.getByRole('button', { name: '重试博主资料连接' }).click();
    await page.getByRole('button', { name: '重试博主资料连接' }).waitFor({ state: 'hidden' });
    assert.deepEqual(errors, []);
    console.log('Both visible libraries recovered at 390px. Hidden retries stopped, cached content survived, and manual retry succeeded.');
  } finally {
    await browser.close();
  }
}

main().catch((error) => { console.error(error); process.exitCode = 1; });

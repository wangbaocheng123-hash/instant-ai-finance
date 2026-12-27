import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

const projectRoot = new URL('../', import.meta.url);
const readSource = (relativePath) => readFile(new URL(relativePath, projectRoot), 'utf8');

test('blogger API exposes the owner media workspace without a public write path', async () => {
  const api = await readSource('src/instant-ai/api.ts');
  assert.match(api, /'\/api\/blogger-library\/status'/u);
  assert.match(api, /'\/api\/blogger-library\/creators'/u);
  assert.match(api, /blogger-library\/creators\/\$\{encodeURIComponent\(creatorId\)\}\/works/u);
  assert.match(api, /blogger-library\/works\/\$\{encodeURIComponent\(workKey\)\}/u);
  assert.match(api, /saveBloggerTitle/u);
  assert.match(api, /saveBloggerVideoText/u);
  assert.match(api, /transcribeBloggerWork/u);
  assert.match(api, /doubao-transcribe/u);
  assert.match(api, /method: 'POST'/u);
});

test('blogger panel reuses the owner player and requires explicit paid ASR confirmation', async () => {
  const panel = await readSource('src/instant-ai/BloggerPanel.ts');
  const apiCalls = [...panel.matchAll(/instantApi\.([A-Za-z0-9_]+)/gu)].map((match) => match[1]);
  assert.deepEqual(
    [...new Set(apiCalls)].sort(),
    [
      'bloggerCreatorWorks', 'bloggerCreators', 'bloggerLearning', 'bloggerLibraryStatus', 'bloggerProcessing',
      'bloggerWork', 'extractBloggerKeywords', 'processBloggerWork', 'retryBloggerProcessing',
      'saveBloggerInterpretation', 'saveBloggerKeywords', 'saveBloggerLearned', 'saveBloggerTitle',
      'saveBloggerVideoText', 'setBloggerProcessing', 'startBloggerTranscription', 'transcribeBloggerWork',
    ],
  );
  assert.match(panel, /createElement\('video'\)/u);
  assert.match(panel, /video\.controls = true/u);
  assert.match(panel, /video\.playsInline = true/u);
  assert.match(panel, /视频原文/u);
  assert.match(panel, /豆包识别文字/u);
  assert.match(panel, /if \(imageWork && detail\.audio_url\) detailTabs\.splice\(2, 0, \['audio-text', '音频原文'\]\)/u);
  assert.match(panel, /actions\.append\(this\.audioButton\(detail, '播放配套原声'\), transcript\)/u);
  assert.match(panel, /engine === 'doubao' && !window\.confirm\('[^']*可能产生费用[^']*'\)/u);
  assert.match(panel, /一键补做原文 \+ 标题 \+ AI关键词/u);
  assert.match(panel, /window\.setInterval\(\(\) => void this\.pollProcessing\(\), 4_000\)/u);
  assert.match(panel, /新视频传输完成后，系统会自动识别原文并提炼关键词/u);
  assert.match(panel, /北京推送触发/u);
  assert.match(panel, /model-image-gallery/u);
  assert.match(panel, /video\.addEventListener\('waiting', showBuffering\)/u);
  assert.match(panel, /timeZone: 'Asia\/Shanghai'/u);
  assert.match(panel, /视频原文.*AI关键词/su);
  assert.match(panel, /作者互动/u);
  assert.match(panel, /粉丝评论/u);
  assert.match(panel, /评股/u);
  assert.match(panel, /AI关键词/u);
  assert.match(panel, /解读感悟/u);
  assert.match(panel, /isAuthorComment/u);
  assert.doesNotMatch(panel, /kind\.includes\('author'\)/u);
  assert.doesNotMatch(panel, /投资思路|智能问答/u);
  assert.match(panel, /awaiting_asr_approval/u);
  assert.match(panel, /豆包只在主人确认后调用/u);
  assert.doesNotMatch(panel, /FinanceItem|<img|cover_url/u);
});

test('creator switching and add creator stay anchored to the Beijing collector', async () => {
  const panel = await readSource('src/instant-ai/BloggerPanel.ts');
  assert.match(panel, /blogger-creator-switch/u);
  assert.match(panel, /\+ 新增博主/u);
  assert.match(panel, /https:\/\/collector\.grandpaamu\.com\//u);
  assert.doesNotMatch(panel, /collector\.grandpaamu\.com\/collector/u);
  assert.match(panel, /dataset\.creatorId = creator\.creator_id/u);
});

test('main shell retains an independent blogger entry alongside robotics', async () => {
  const [app, styles] = await Promise.all([
    readSource('src/instant-ai/InstantFinanceApp.ts'),
    readSource('src/instant-ai/styles.css'),
  ]);
  assert.match(app, /data-target="blogger-library"/u);
  assert.match(app, /new BloggerPanel\(\)/u);
  assert.match(app, /\[this\.modelMrPanel, this\.bloggerPanel\]/u);
  assert.match(app, /panel\.element\.hidden\) panel\.pauseRefresh\(\);\s*else void panel\.refresh\(\)/u);
  assert.ok(app.indexOf('data-target="model-mr"') < app.indexOf('data-target="blogger-library"'));
  assert.ok(app.indexOf('grid.append(this.modelMrPanel.element)') < app.indexOf('grid.append(this.bloggerPanel.element)'));
  assert.doesNotMatch(app, /data-target="topic-monitor"/u);
  assert.match(app, /new RobotPanel\(this.topicPanel\)/u);
  assert.match(styles, /repeat\(9, minmax\(40px, 1fr\)\)/u);
});

test('Model Mr loads automatic processing state on entry and describes the two-step pipeline', async () => {
  const panel = await readSource('src/instant-ai/ModelMrPanel.ts');
  assert.match(panel, /instantApi\.modelMrProcessing\(\)\.catch\(\(\) => null\)/u);
  assert.match(panel, /豆包识别原文 → AI关键词提炼，并在原题和封面均无标题时补充标题 → 保存展示/u);
  assert.match(panel, /开头画面只用于识别标题，绝不写入视频原文/u);
  assert.match(panel, /同一次关键词调用会根据原文补充标题/u);
  assert.match(panel, /封面标题/u);
  assert.match(panel, /AI原文标题/u);
  assert.match(panel, /人工标题/u);
  assert.match(panel, /无需逐条点击/u);
  assert.match(panel, /最近 \$\{status\.initial_recovery_hours\} 小时/u);
  assert.match(panel, /后台执行器/u);
  assert.match(panel, /紧急暂停自动处理/u);
  assert.doesNotMatch(panel, /查看设置与处理状态/u);
});

test('Model Mr player reports mobile buffering while the browser resumes range playback', async () => {
  const panel = await readSource('src/instant-ai/ModelMrPanel.ts');
  assert.match(panel, /video\.addEventListener\('waiting', showBuffering\)/u);
  assert.match(panel, /video\.addEventListener\('stalled', showBuffering\)/u);
  assert.match(panel, /正在自动续传本地视频/u);
  assert.match(panel, /网络波动时会自动分段续传/u);
});

test('Model Mr renders work and comment times in Beijing time', async () => {
  const panel = await readSource('src/instant-ai/ModelMrPanel.ts');
  assert.match(panel, /timeZone: 'Asia\/Shanghai'/u);
});

import { WatchStatus } from './WatchStatus';
import { RobotOverview } from './RobotOverview';
import type { TopicPanel } from './TopicPanel';
import './robot-research.css';
import { type OpinionSnapshot, type PlatformHotDay, type SnapshotSource, type RestrictedPlatform } from "./RobotOpinionPanel.js";
import { RobotGptPanel } from "./RobotGptPanel.js";
import { instantApi } from './api.js';
import { robotSourceLabel } from './robotSourceLabel.js';

interface DatePoint {
  day: string;
  scope: string;
  state: string;
  sample: string;
  version: number;
  as_of: string;
  raw: number;
  effective: number;
  events: number;
  spread: number;
  denominator: number | null;
  share: number | null;
  heat?: number | null;
  positive: number;
  neutral: number;
  negative: number;
  risk: number;
  verified_releases: number;
  preprints: number;
  commercial_claims: number;
  verified_industry_reports: number;
  expectations: number;
  categories: Record<string, number>;
  companies: Record<string, number>;
  regions: Record<string, number>;
}
interface Source {
  key: string;
  name: string;
  url: string;
  channel: string;
  cohort: string;
  region: string;
  error: string | null;
  state: string;
  seen: number | null;
  relevant: number | null;
  checked: string | null;
  last_ok: string | null;
  success_rate: number | null;
  enabled_at: string;
}
interface Evidence {
  publisher?: string;
  src: string;
  title: string;
  url: string;
  published: string;
  seen: string;
  name: string;
  cohort: string;
  stage: string;
  version: number;
  categories: string[];
}
export interface RobotRules { anchors: string[]; categories: Record<string, string[]>; warning: number }
export interface RobotActivityPoint {
  cohort?: 'v1' | 'v2';
  day: string;
  value: number | null;
  state: 'complete' | 'partial' | 'live' | 'missing';
  news_share: number | null;
  news_count: number | null;
  news_total: number | null;
  platform_share: number | null;
  platform_count: number;
  platform_total: number;
}
export interface RobotSnapshot {
  state: string;
  today: string;
  started?: string;
  last_tick?: string;
  fixed_version?: string;
  fixed_sources?: string[];
  version?: number;
  rules?: RobotRules;
  rule_history?: Array<{ version: number; effective: string; data: RobotRules }>;
  today_points?: Record<string, DatePoint>;
  activity?: RobotActivityPoint[];
  series?: Record<string, DatePoint[]>;
  external?: Array<{ src: string; day: string; metric: string; value: number; seen: string; url: string }>;
  hotlist?: Array<{ day: string; partial?:boolean; score: number; hours: number; observations: number; topics: number; best_rank: number | null }>;
  hot_platforms?: PlatformHotDay[];
  platform_sources?: SnapshotSource[];
  restricted_platforms?: RestrictedPlatform[];
  youtube_configured?: boolean;
  opinion?: OpinionSnapshot;
  hot_details?: Array<{ src: string; name?: string; title: string; url: string; best_rank: number; hours: number }>;
  sources?: Source[];
  highlights?: Evidence[];
  latest_heat?: DatePoint | null;
  growth?: Record<string, number | null>;
  rank_trends?: Record<string, Record<string, { count: number; growth: number | null }>>;
  heat_alert?: { day: string; heat: number; baseline: number; threshold: number } | null;
}
export type RobotEvidenceScope = 'fixed' | 'expanded' | 'professional' | 'search';
export interface RobotEvidencePage {
  items: Evidence[];
  total: number;
  offset?: number;
  counts?: Record<RobotEvidenceScope, number>;
}
type Metric = 'raw' | 'effective' | 'events' | 'spread' | 'denominator' | 'risks' | 'search' | 'share' | 'heat' | 'hotlist' | 'technology' | 'commercial' | 'tone' | 'gdelt' | 'views';

const METRICS: [Metric, string][] = [
  ['raw','原始条目'], ['effective','有效信息'], ['events','事件估计'], ['share','报道占比 %'], ['heat','固定新闻相对热度'],
  ['hotlist','科技热榜'], ['spread','新闻传播出处'], ['denominator','固定样本全部报道'],
  ['technology','开源发布与论文'], ['commercial','产业经营进展'], ['tone','倾向线索'],
  ['risks','风险线索'], ['search','主动检索线索'],
  ['gdelt','全球媒体数据库报道量'], ['views','英文维基百科阅读量'],
];
const RANGES: [number,string][] = [[7,'7日'],[20,'20日'],[30,'30日'],[90,'90日'],[182,'半年'],[365,'一年'],[0,'全部']];
const CHANNELS: Record<string,string> = { 'instant-ai':'即时 AI', topic:'题材抓取', public:'公开订阅', professional:'专业来源',
  database:'国际新闻数据库', attention:'关注度辅助', hotlist:'平台热榜', 'popular-list':'公开热门列表', 'trending-search':'地区搜索趋势', search:'主动检索' };
const STAGES: Record<string,string> = { preprint:'预印本', verified_release:'官方开源发布', expectation:'规划或预期',
  commercial_claim:'经营进展报道待核', verified_industry_report:'IFR 官方产业经营统计', reported:'报道线索' };
const SHOW_STATE: Record<string,string> = { ok:'正常', error:'异常', paused:'已停用', pending:'待检查', stale:'更新延迟',
  complete:'覆盖达标', live:'今日累计', partial:'覆盖不足', observed:'已观测' };

function el<K extends keyof HTMLElementTagNameMap>(tag: K, value?: string, className?: string): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (value !== undefined) node.textContent = value;
  if (className) node.className = className;
  return node;
}

const format = (value: number | null | undefined, suffix = ''): string =>
  value == null ? '—' : value.toLocaleString('zh-CN', { maximumFractionDigits: 2 }) + suffix;

const timestamp = (value?: string | null): string => value?.length === 10 ? value : value
  ? new Date(value).toLocaleString('zh-CN', { timeZone:'Asia/Shanghai', hour12: false }) : '—';

function link(url: string, label: string): HTMLElement {
  if (!/^https?:\/\//i.test(url)) return el('span', label);
  const a = el('a', label);
  a.href = url;
  a.target = '_blank';
  a.rel = 'noopener noreferrer';
  return a;
}

export class RobotPanel {
  readonly element = el('article', undefined, 'finance-panel robot-panel');
  private readonly body = el('div', undefined, 'panel-body robot-body');
  private readonly badge = el('span', '等待采集', 'panel-count');
  private readonly chartHost = el('div', undefined, 'robot-chart');
  private readonly overview = new RobotOverview(day=>this.selectDay(day), range=>this.setRange(range), action=>this.openTopics(action));
  private readonly watches:WatchStatus;
  private readonly tools = el('div', undefined, 'ro-tools');
  private readonly analysis = el('div');
  private readonly gpt = new RobotGptPanel();
  private active = false;
  private range = 30;
  private metric: Metric = 'effective';
  private scope = 'fixed';
  private snapshot: RobotSnapshot | null = null;
  private request = 0;
  private busy = false;
  private evidenceRequest = 0;
  private day = '';
  private evidenceOffset = 0;
  private inspectEvidence?: (day: string) => void;
  private chartObserver: ResizeObserver | null = null;
  private zoom = 0;

  constructor(private topics:TopicPanel) {
    this.overview.health.onRefresh=()=>void topics.channels.reload();
    topics.channels.onStatus=(data,stale)=>this.overview.health.update(data,stale);
    this.watches=new WatchStatus(topics.element.querySelector<HTMLElement>('.tm-watch-strip')!, (id,job)=>{
      this.openTopics('restore');
      topics.openWatch(id,job);
    });
    this.overview.element.querySelector('.ro-grid')!.append(this.watches.element);
    this.overview.element.querySelector('.ro-grid')!.after(this.gpt.trend);
    topics.element.addEventListener('watch-changed',()=>this.watches.refresh());
    this.tools.hidden = true;
    this.tools.append(topics.element);
    this.overview.mountTools(this.tools);
    topics.element.addEventListener('topic-complete', () => {
      if(this.active) void this.refresh();
    });
    this.element.dataset.section = 'robot-monitor';
    this.element.hidden = true;
    const header = el('header', undefined, 'panel-header');
    const title = el('div', undefined, 'panel-heading');
    title.append(el('h2','机器人信息监测'), el('span','公开来源 · 每日归档'));
    header.append(title, this.badge);
    this.analysis.append(el('p','正在读取监测数据…'));
    this.body.append(this.overview.element, this.analysis);
    this.element.append(header, this.body);
  }

  openTopics(action:string): void {
    if(action==='overview'){
      if(this.tools.hidden)return;
      this.topics.returnToOverview();
      this.tools.hidden=true;
      this.overview.manage(false);
      return;
    }
    this.tools.hidden=false;
    this.overview.manage(true);
    if(this.topics.element.hidden)this.topics.show(true);
    if(action==='douyin')this.topics.openDouyinBoard();
    if(action==='query'||action==='authors')this.topics.openRobotQuery(this.day||this.snapshot?.today||'', action==='authors');
    if(action==='channels')this.topics.channels.open();
  }

  private setRange(range:number):void {
    this.range=range;
    this.zoom=0;
    void this.refresh(true);
  }

  show(active: boolean): void {
    this.active = active;
    this.element.hidden = !active;
    this.element.classList.toggle('is-active', active);
    if (!active) {
      this.overview.hide();
      this.gpt.show(false);
      this.inspectEvidence = undefined;
    }
    this.watches.show(active);
    this.topics.channels.watch(active);
    if(!this.tools.hidden)this.topics.show(active);
    if (!active) this.chartObserver?.disconnect();
    else void this.refresh();
  }

  async refresh(force = false): Promise<void> {
    if (!this.active || document.visibilityState === 'hidden' || (this.busy && !force)) return;
    // Refresh may run on app resume. Preserve any open keyword editor.
    if (!force && this.body.querySelector('form:focus-within')) return;
    if(force)this.watches.refresh();
    if(force && !this.tools.hidden)void this.topics.refresh();
    else if(force)void this.topics.channels.reload();
    const request = ++this.request;
    this.busy = true;
    try {
      const data = await instantApi.robotSnapshot(this.range);
      if (request !== this.request || !this.active) return;
      if(!data.today)throw new Error('统计日期缺失');
      if(this.day===this.snapshot?.today && this.day!==data.today){
        this.day=data.today;
        this.evidenceOffset=0;
      }
      this.snapshot = data;
      this.badge.textContent = data.state === 'starting' ? '首次采集中' : data.state === 'stale' ? '更新延迟' : '汇总任务正常';
      this.render();
    } catch {
      if (request !== this.request || !this.active) return;
      this.badge.textContent = '暂未更新';
      if (!this.snapshot) {
        const retry = el('button','重试');
        retry.type = 'button';
        retry.onclick = () => void this.refresh(true);
        this.analysis.replaceChildren(el('p','暂时读不到机器人监测数据。'), retry, this.gpt.element);
        this.gpt.show(true);
      }
    } finally {
      if (request === this.request) this.busy = false;
    }
  }

  private section(title: string): HTMLElement {
    const section = el('section', undefined, 'robot-section');
    section.append(el('h3', title));
    return section;
  }

  private render(): void {
    const data = this.snapshot;
    if (!data) return;
    this.chartObserver?.disconnect();
    this.analysis.replaceChildren();
    if(!this.day || this.day>data.today || (this.range && Date.parse(data.today)-Date.parse(this.day)>=this.range*86400000)){
      this.day=data.today;
      this.evidenceOffset=0;
    }
    this.overview.render(data,this.range,this.day,RANGES);
    if (data.state === 'starting') {
      this.analysis.append(el('p', '正在等待首轮真实采集。没有数据的日期会留空。'));
    }

    const history = this.history(data);
    this.gpt.setActivity(data.activity ?? []);
    const today = data.today_points?.['fixed'];
    const overview = this.section('全球机器人信息总览');
    const sample = data.fixed_version?.replace(/^fixed-v(\d+)$/, '第 $1 版');
    overview.append(el('p', `${data.today} 北京时间实时累计 · 固定样本 ${sample || '待初始化'}，规则 v${data.version || '—'}`));
    const cards = el('div', undefined, 'robot-cards');
    const labelData = [
      ['扩展新闻（含固定）',format(data.today_points?.expanded?.effective)],
      ['专业与科研',format(data.today_points?.professional?.effective)],
      ['主动检索线索',format(data.today_points?.search?.effective)],
      ['固定新闻原始条目',format(today?.raw)], ['固定新闻去重篇数',format(today?.effective)],
      ['固定新闻事件估计',format(today?.events)], ['固定新闻报道占比',format(today?.share,'%')],
      ['固定样本最近可比日热度',format(data.latest_heat?.heat)], ['固定来源正常',`${(data.sources || []).filter(s => s.cohort === 'fixed' && s.state === 'ok').length} / ${data.fixed_sources?.length ?? '—'}`],
      ['固定新闻正向线索占比',format(today?.effective ? today.positive / today.effective * 100 : null,'%')],
      ['固定新闻负向线索占比',format(today?.effective ? today.negative / today.effective * 100 : null,'%')],
    ];
    for (const [label, amount] of labelData) {
      const card = el('div', undefined, 'robot-card');
      card.append(el('span',label), el('strong',amount));
      cards.append(card);
    }
    overview.append(cards, el('p', `固定新闻完整日增长率 · 昨日 ${format(data.growth?.['1'],'%')} · 7日 ${format(data.growth?.['7'],'%')} · 20日 ${format(data.growth?.['20'],'%')} · 30日 ${format(data.growth?.['30'],'%')}`),
      el('p','固定新闻样本以此前 28 个达标完整日为基准 100，可在历史趋势中查看。'));
    this.analysis.append(this.gpt.element, history, overview, this.rankings(data), this.alerts(data), this.sources(data), this.rules(data));
    this.gpt.show(true);
  }

  private selectDay(day: string): void {
    if (!day || !this.active) return;
    if(!this.snapshot || day>this.snapshot.today)return;
    this.day = day;
    if(this.range && Date.parse(this.snapshot.today)-Date.parse(day)>=this.range*86400000){
      this.setRange(0);
      return;
    }
    this.overview.day(day);
    this.inspectEvidence?.(day);
  }

  private history(data: RobotSnapshot): HTMLElement {
    const section = this.section('历史趋势与来源追溯');
    const metric = el('select');
    metric.setAttribute('aria-label','趋势指标');
    for (const [value,label] of METRICS) { const option = el('option', label); option.value = value; metric.append(option); }
    metric.value = this.metric;
    const scope = el('select');
    scope.setAttribute('aria-label','统计样本');
    for (const [value,label] of [['fixed','固定样本'],['expanded','扩展样本'],['professional','专业产业'],['search','检索线索']]) {
      const option = el('option', label); option.value = value!; scope.append(option);
    }
    scope.value = this.scope;
    const zoom = el('button',this.zoom ? '还原曲线' : '放大近 7 日');
    zoom.type = 'button';
    const day = el('input');
    day.type = 'date';
    day.max = data.today;
    day.value = this.day || data.today;
    day.setAttribute('aria-label', '追溯日期（北京时间）');
    const point = el('p', undefined, 'robot-point');
    const evidenceHost = el('div');
    this.inspectEvidence = (selected: string) => {
      this.evidenceOffset = 0;
      day.value = selected;
      void this.showEvidence(evidenceHost, selected);
    };
    day.onchange = () => { if (day.value) this.selectDay(day.value); };
    metric.onchange = () => { this.metric = metric.value as Metric; draw(); };
    scope.onchange = () => { this.scope = scope.value; draw(); };
    zoom.onclick = () => { this.zoom = this.zoom ? 0 : 7; zoom.textContent = this.zoom ? '还原曲线' : '放大近 7 日'; draw(); };
    const canvas = el('canvas');
    canvas.setAttribute('aria-label','趋势图，可用日期输入读取证据');
    this.chartHost.replaceChildren(canvas);
    const draw = () => this.draw(canvas, point, data, day => this.selectDay(day));
    section.append(el('p','这里展开总热度下面的单项指标。选同一天查看采集记录，或在 GPT 日报中查看两路共同出处和补充发现。'), el('div', undefined, 'robot-controls'));
    section.lastElementChild?.append(metric, scope, zoom, day);
    section.append(this.chartHost, point, evidenceHost);
    this.chartObserver = new ResizeObserver(draw);
    this.chartObserver.observe(this.chartHost);
    if (this.day) void this.showEvidence(evidenceHost, this.day);
    else this.evidenceRows(evidenceHost, data.highlights || []);
    return section;
  }

  private draw(canvas: HTMLCanvasElement, point: HTMLElement, data: RobotSnapshot, inspect: (day: string) => void): void {
    const ctx = canvas.getContext('2d');
    if (!ctx || !canvas.clientWidth) return;
    const width = canvas.clientWidth;
    const height = 220;
    const pixel = Math.min(2, window.devicePixelRatio || 1);
    canvas.width = width * pixel;
    canvas.height = height * pixel;
    ctx.setTransform(pixel,0,0,pixel,0,0);
    const colors = ['#2463bd','#b64b42','#388171'];
    const warning = this.metric === 'heat' ? '相对热度只使用固定样本和完整可比日。'
      : this.metric === 'hotlist' ? '多榜公开样本 · 每次观测计 1 ÷ 排名。上方舆情按平台列出覆盖小时。'
      : this.metric === 'commercial' ? '蓝色为专业统计发布，红色为经营报道待核，绿色为企业规划线索。'
      : this.metric === 'tone' ? '蓝色为正向、红色为负向、绿色为中性标题线索。'
      : ['gdelt','views'].includes(this.metric) ? '外部源按协调世界时归档，日期用于观察该来源的走势。'
      : this.metric === 'technology' ? '蓝色为官方开源版本发布，红色为预印本。'
      : '点击数据点查看当日记录，断线表示未取得可用数据。';
    point.textContent = warning;
    const lines = new Map<string, Array<number | null>>();
    const expanded = new Map((data.series?.expanded ?? []).map(row => [row.day, row]));
    for (const row of data.series?.[this.metric === 'heat' ? 'fixed' : ['technology','commercial'].includes(this.metric) ? 'professional'
      : this.metric === 'denominator' ? 'fixed' : this.metric === 'search' ? 'search' : this.scope] || []) {
      const value: Record<string, Array<number | null>> = {
        raw:[row.raw],effective:[row.effective],events:[row.events],share:[row.state === 'partial' ? null : row.share],
        heat:[row.heat ?? null],technology:[row.verified_releases,row.preprints],
        commercial:[row.verified_industry_reports, expanded.get(row.day)?.commercial_claims ?? null,
          expanded.get(row.day)?.expectations ?? null],
        tone:[row.positive,row.negative,row.neutral],spread:[row.spread],denominator:[row.denominator],
        risks:[row.risk],search:[row.effective],
      };
      if (value[this.metric]) lines.set(row.day,value[this.metric]!);
    }
    if (this.metric === 'commercial') for (const row of data.series?.expanded ?? []) {
      if (!lines.has(row.day)) lines.set(row.day, [null, row.commercial_claims, row.expectations]);
    }
    if (this.metric === 'hotlist') for (const row of data.hotlist || []) lines.set(row.day,[row.score]);
    if (this.metric === 'gdelt' || this.metric === 'views') {
      const want = this.metric === 'gdelt' ? 'articles' : 'pageviews';
      for (const row of data.external || []) if (row.metric === want) lines.set(row.day,[row.value]);
    }
    const indexes = [...lines.keys()].sort();
    const end = new Date(`${data.today}T00:00:00Z`).getTime();
    const first = this.zoom || this.range
      ? end - ((this.zoom || this.range) - 1) * 86400000
      : new Date(`${indexes[0] || data.today}T00:00:00Z`).getTime();
    const count = Math.max(1, Math.round((end - first) / 86400000) + 1);
    const dates = Array.from({length: count}, (_, i) => new Date(first + i * 86400000).toISOString().slice(0, 10));
    const values = dates.map(day => lines.get(day) ?? []);
    const flat = values.flat().filter((number): number is number => number !== null);
    ctx.font = '12px system-ui';
    ctx.fillStyle = '#52637b';
    if (!flat.length) {
      ctx.fillText('该时间范围暂无可用数据', 14, 75);
      canvas.onclick = null;
      return;
    }
    const max = Math.max(1, flat.reduce((a,b) => Math.max(a,b),0));
    const left = 42, top = 12, plotWidth = width - left - 16, plotHeight = 168;
    const x = (index: number): number => left + (dates.length < 2 ? plotWidth/2 : plotWidth * index / (dates.length - 1));
    const y = (value: number): number => top + plotHeight * (1 - value/max);
    for (let tick = 0; tick <= 4; tick++) {
      const value = max * tick / 4;
      ctx.strokeStyle = '#e0e7ef';
      ctx.beginPath(); ctx.moveTo(left,y(value)); ctx.lineTo(left+plotWidth,y(value)); ctx.stroke();
      ctx.fillText(format(value), 0, y(value) + 3, left - 3);
    }
    for (let series = 0; series < (['tone','commercial'].includes(this.metric) ? 3 : this.metric === 'technology' ? 2 : 1); series++) {
      const drawColor = colors[series]!;
      ctx.strokeStyle = drawColor;
      ctx.fillStyle = drawColor;
      ctx.lineWidth = 2;
      let last: [number,number] | null = null;
      values.forEach((value,index) => {
        const amount = value[series];
        if (amount == null) { last = null; return; }
        const coords: [number,number] = [x(index), y(amount)];
        if (last) { ctx.beginPath(); ctx.moveTo(...last); ctx.lineTo(...coords); ctx.stroke(); }
        if (dates.length < 100 || !last) { ctx.beginPath(); ctx.arc(...coords, 2.5, 0, 2*Math.PI); ctx.fill(); }
        last = coords;
      });
    }
    ctx.fillStyle = '#52637b';
    ctx.fillText(dates[0] || '', left, 200);
    ctx.textAlign = 'right'; ctx.fillText(dates[dates.length - 1] || '', width-5, 200); ctx.textAlign = 'left';
    const indexAt = (event: MouseEvent): number => Math.min(dates.length-1,
      Math.max(0, Math.round((event.clientX - canvas.getBoundingClientRect().left - left) / plotWidth * (dates.length-1))));
    canvas.onpointermove = (event) => {
      const index = indexAt(event);
      const day = dates[index];
      const pointScope = this.metric === 'heat' ? 'fixed'
        : ['technology','commercial'].includes(this.metric) ? 'professional'
      : this.metric === 'denominator' ? 'fixed' : this.metric === 'search' ? 'search' : this.scope;
      const state = data.series?.[pointScope]?.find(row=>row.day===day)?.state;
      const detail = !['gdelt','views','hotlist'].includes(this.metric) && state ? ' · ' + (SHOW_STATE[state] || '暂不可用') : '';
      point.textContent = day + ' · ' + (values[index]?.length ? values[index]?.map(v => format(v)).join(' / ') : '缺失') + detail;
    };
    canvas.onpointerleave = () => { point.textContent = warning; };
    canvas.onclick = (event) => {
      const selected = dates[indexAt(event)];
      if (selected && !['gdelt','views','hotlist'].includes(this.metric)) inspect(selected);
    };
  }

  private async showEvidence(container: HTMLElement, day: string): Promise<void> {
    const request = ++this.evidenceRequest;
    container.replaceChildren(el('p',`正在读取 ${day} 的来源记录…`));
    try {
      const page = await instantApi.robotEvidence(day,this.evidenceOffset);
      if (request !== this.evidenceRequest) return;
      container.replaceChildren(el('h4', `${day} · ${page.total} 条来源记录`));
      this.evidenceRows(container,page.items);
      const controls = el('div', undefined, 'robot-controls');
      if (this.evidenceOffset > 0) {
        const prev = el('button','上一页'); prev.onclick = () => { this.evidenceOffset -= 80; void this.showEvidence(container,day); }; controls.append(prev);
      }
      if (this.evidenceOffset + page.items.length < page.total) {
        const next = el('button','下一页'); next.onclick = () => { this.evidenceOffset += 80; void this.showEvidence(container,day); }; controls.append(next);
      }
      container.append(controls);
    } catch {
      if (request !== this.evidenceRequest) return;
      container.replaceChildren(el('p','来源读取失败，可重新选择日期。'));
    }
  }

  private evidenceRows(container: HTMLElement, entries: Evidence[]): void {
    const list = el('ul', undefined, 'robot-list');
    for (const row of entries) {
      const item = el('li');
      item.append(link(row.url,row.title), el('small', `${robotSourceLabel(row.src,row.name)} · ${STAGES[row.stage] || '报道线索'} · 发布 ${timestamp(row.published)} · 入库 ${timestamp(row.seen)} · 规则 v${row.version}`));
      list.append(item);
    }
    container.append(entries.length ? list : el('p','此处暂无可展示的来源记录。'));
  }

  private rankings(data: RobotSnapshot): HTMLElement {
    const section = this.section('细分产业、企业和来源地区');
    const panel = el('div', undefined, 'robot-ranked');
    const today = data.today_points?.['expanded'];
    for (const [title, values, field] of [
      ['细分产业',today?.categories,'categories'],['企业',today?.companies,'companies'],['媒体来源地区',today?.regions,'regions'],
    ] as const) {
      const box = el('div');
      box.append(el('h4',title));
      const rows = Object.entries(values || {}).sort((a,b) => b[1]-a[1]);
      const list = el('ol');
      const rest = el('ol');
      rest.start = 13;
      for (const [name,value] of rows) {
        const trend = data.rank_trends?.[field]?.[name];
        const label = name + ' · ' + value + (trend ? ' · 固定样本 7 日 ' + format(trend.growth, '%') : '');
        const target = list.childElementCount < 12 ? list : rest;
        target.append(el('li',label));
      }
      box.append(rows.length ? list : el('p','今天暂无记录'));
      if (rest.childElementCount) {
        const more = el('details');
        more.append(el('summary',`其余 ${rest.childElementCount} 项`),rest);
        box.append(more);
      }
      panel.append(box);
    }
    section.append(el('p','扩展新闻今日累计，单篇可有多个标签。地区按媒体所在地统计。7 日增幅取截至昨天的连续 14 个同口径完整日，前 7 天至少 3 篇才计算。'), panel);
    return section;
  }

  private alerts(data: RobotSnapshot): HTMLElement {
    const section = this.section('异常预警与产业证据');
    const alert = data.heat_alert;
    section.append(el('p', alert
      ? `${alert.day} 固定样本热度 ${alert.heat} 超过阈值 ${alert.threshold}，请查看当日证据。`
      : '还没有覆盖达标的热度异常。'));
    const sources = data.sources?.filter(row => row.error || row.state === 'stale') || [];
    if (sources.length) section.append(el('p',`${sources.length} 个来源有读取或权限异常。详情见来源状态。`,'robot-error'));
    const samples = data.today_points?.['professional'];
    const search = data.today_points?.['search'];
    const expanded = data.today_points?.['expanded'];
    section.append(el('p',`今日 · 开源正式发布 ${format(samples?.verified_releases)} · 预印本 ${format(samples?.preprints)} · 主动检索线索 ${format(search?.effective)} · 官方产业经营统计发布 ${format(samples?.verified_industry_reports)} · 经营报道待核 ${format(expanded?.commercial_claims)} · 风险线索 ${format(expanded?.risk)}`));
    const list = el('ul', undefined, 'robot-list');
    for (const item of data.hot_details || []) {
      const row = el('li');
      row.append(link(item.url,item.title), el('small', `${robotSourceLabel(item.src,item.name || '公开热榜')} · 最高第 ${item.best_rank} 名 · 观测上榜 ${item.hours} 小时段`));
      list.append(row);
    }
    section.append(list, el('p','榜单只记录已观测的公开排名。搜索只计实际返回并核对的条目。'));
    return section;
  }

  private sources(data: RobotSnapshot): HTMLElement {
    const section = this.section('来源和运行状态');
    section.append(el('p', `最近汇总 ${timestamp(data.last_tick)} · 公开读取，无付费接口调用`));
    const details = el('details');
    details.append(el('summary',`查看 ${data.sources?.length ?? 0} 个来源`));
    const list = el('ul', undefined, 'robot-list');
    for (const source of data.sources || []) {
      const item = el('li');
      item.append(link(source.url,robotSourceLabel(source.key,source.name)),el('small',
        `${CHANNELS[source.channel] || source.channel} · ${source.cohort === 'fixed' ? '固定样本' : '独立来源'} · ${SHOW_STATE[source.state] || source.state}${source.error ? ' · '+source.error : ''} · 最近成功 ${timestamp(source.last_ok)}`),
      el('small',`有效条目 ${format(source.relevant)} · 已观察条目 ${format(source.seen)} · 7 日检查成功率 ${format(source.success_rate,'%')} · 启用 ${timestamp(source.enabled_at)}`));
      list.append(item);
    }
    details.append(list);
    section.append(details);
    return section;
  }

  private rules(data: RobotSnapshot): HTMLElement {
    const section = this.section('关键词与预警设置');
    if (!data.rules) return section;
    const details = el('details');
    details.append(el('summary',`当前分类规则 v${data.version}`));
    const form = el('form', undefined, 'robot-rule-form');
    const anchors = el('textarea'); anchors.value = data.rules.anchors.join('\n');
    const categories = el('textarea'); categories.value = JSON.stringify(data.rules.categories,null,2);
    const warning = el('input'); warning.type = 'number'; warning.min = '110'; warning.max = '1000'; warning.value = String(data.rules.warning);
    for (const [name,input] of [['补充机器人关键词，每行一个',anchors],['细分分组与关键词（JSON）',categories],['相对热度阈值，基准 100',warning]] as const) {
      const label = el('label',name); label.append(input); form.append(label);
    }
    const button = el('button','保存新版本'); button.type = 'submit';
    const feedback = el('p');
    form.onsubmit = async (event) => {
      event.preventDefault();
      button.disabled = true;
      try {
        const changed = await instantApi.saveRobotRules({ anchors: anchors.value.split('\n').map(term=>term.trim()).filter(Boolean),
          categories: JSON.parse(categories.value || '{}'), warning:Number(warning.value) });
        feedback.textContent = `v${changed.version} 已保存，${changed.effective} 起生效。`;
      } catch (error) {
        feedback.textContent = error instanceof SyntaxError ? '请检查分组 JSON 格式。'
          : error instanceof Error ? error.message : '保存失败。';
      } finally { button.disabled = false; }
    };
    form.append(button, feedback);
    details.append(el('p','规则按北京时间次日生效，历史版本保留。内置多语种词与自定义词共同使用。'), form);
    const history = el('ul');
    for (const rule of data.rule_history || []) {
      history.append(el('li', `v${rule.version} · ${rule.version === 1 ? '内置' : rule.effective} · 阈值 ${rule.data.warning}`));
    }
    details.append(history);
    section.append(details);
    return section;
  }
}

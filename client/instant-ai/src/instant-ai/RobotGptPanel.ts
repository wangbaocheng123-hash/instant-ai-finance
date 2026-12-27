import { instantApi } from './api.js';
import type { RobotActivityPoint } from './RobotPanel.js';

type Metric = { value: number | null; reason: string | null };
type Link = { title: string; url: string };
type Source = Link & { id: string; published_at: string | null; kind: string };
type Job = { state: string; updated: string | null; message: string | null; attempts?: number };
type DayPoint = { day: string; news_count: number | null; event_count?: number | null; heat: number | null;
  heat_reason?: string | null; received?: string; revision?: number; state: string };

export interface RobotGptSnapshot {
  day: string;
  days: number;
  target: string;
  target_status: Job;
  schedule?: { state: 'enabled' | 'active' | 'inactive' | 'unknown'; next: string | null };
  status: Job;
  latest: { day: string; received: string; revision: number } | null;
  revision: number | null;
  current_revision: number;
  versions: { revision: number; received: string; state: string }[];
  points: DayPoint[];
  selected: {
    scope: { state: string; sample: string; method: string; regions: string[]; languages: string[]; confidence: string };
    gaps: string[];
    sources: Source[];
    events: { id: string; title: string; kind: string; status: string; summary: string; source_ids: string[] }[];
    external_stats: { metric: string; unit: string; scope: string; value: number | null; reason: string | null; source_id: string | null }[];
  } | null;
  metrics: {
    news_count: number | null; sample_count: number | null; observed_count: number | null; event_count: number | null; share: number | null;
    heat: Metric; day_change: Metric; week_change: Metric;
    count_reason: string | null; share_reason: string | null; tones: Record<string, number> | null;
    categories: [string, number][]; companies: [string, number][];
  } | null;
  cross_unavailable: boolean;
  cross: {
    events_with_shared_source: string[]; shared_urls: number; gpt_only_urls: number; own_only_urls: number; same_title_candidates: number;
    autonomous_observations: number; truncated: boolean; shared: Link[]; candidates: Link[]; gpt_only: Link[]; own_only: Link[];
  } | null;
}

const states: Record<string, string> = {
  queued: '等待授权执行器领取', running: '正在检索', delivered: '报告已收到',
  failed: '本次未取得有效报告', missing: '尚未收到报告', not_due: '北京时间 08:00 后可领取',
};
const coverage: Record<string, string> = { complete: '样本覆盖完整', partial: '样本覆盖有限', unavailable: '样本不可用' };
const rangeOptions = [7, 20, 30, 90, 180, 365, 1460];

function el<K extends keyof HTMLElementTagNameMap>(tag: K, text?: string, cls?: string): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}

function button(label: string, action: () => void): HTMLButtonElement {
  const node = el('button', label);
  node.type = 'button';
  node.onclick = action;
  return node;
}

function display(value: number | null, suffix = ''): string {
  return value === null ? '—' : `${value.toLocaleString('zh-CN', { maximumFractionDigits: 2 })}${suffix}`;
}

function timeLabel(value: string): string {
  return new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false });
}

function links(items: Link[]): HTMLUListElement {
  const list = el('ul', undefined, 'robot-list');
  for (const source of items) {
    const item = el('li');
    const link = el('a', source.title);
    link.href = source.url;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    item.append(link);
    if ('published_at' in source) {
      const original = source as Source;
      item.append(el('small', original.published_at?.replace('T', ' ') ?? '发布时间未知'));
    }
    list.append(item);
  }
  return list;
}

function disclosure(label: string, body: HTMLElement): HTMLDetailsElement {
  const group = el('details');
  group.append(el('summary', label), body);
  return group;
}

export class RobotGptPanel {
  readonly element = el('section', undefined, 'robot-section robot-gpt');
  private readonly content = el('div', undefined, 'robot-gpt-content');
  private readonly status = el('p', '正在读取 GPT 监测状态。');
  private readonly scheduleStatus = el('p', '正在读取日更定时状态。');
  private readonly recent = el('div', undefined, 'robot-gpt-recent');
  private readonly detail = el('div');
  private readonly calendar = el('input');
  private readonly range = el('select');
  private request = 0;
  private active = false;
  private selectedDay?: string;
  private selectedVersion?: number;
  private metric: 'heat' | 'news_count' = 'heat';
  private observer?: ResizeObserver;
  private activity = new Map<string, RobotActivityPoint>();

  constructor() {
    this.calendar.type = 'date';
    this.calendar.setAttribute('aria-label', '查看报告日期');
    this.calendar.onchange = () => this.openDay(this.calendar.value || undefined);
    this.range.setAttribute('aria-label', 'GPT 历史范围');
    for (const days of rangeOptions) {
      const option = el('option', days === 1460 ? '近四年' : `${days} 日`);
      option.value = String(days);
      this.range.append(option);
    }
    this.range.value = '30';
    this.range.onchange = () => void this.refresh();
    this.status.setAttribute('role', 'status');
    const tools = el('div', undefined, 'robot-controls');
    tools.append(this.calendar, this.range, button('刷新状态', () => void this.refresh()));
    this.content.append(this.scheduleStatus, this.status, this.recent, tools, this.detail);
    this.element.append(el('h3', 'GPT 全球产业信息监测'), this.content);
  }

  show(active: boolean): void {
    this.active = active;
    if (active) void this.refresh();
    else this.observer?.disconnect();
  }

  async refresh(): Promise<void> {
    if (!this.active) return;
    const request = ++this.request;
    try {
      const data = await instantApi.robotGpt(Number(this.range.value), this.selectedDay, this.selectedVersion);
      if (request !== this.request || !this.active) return;
      this.render(data);
    } catch {
      if (request === this.request && this.active) {
        this.status.textContent = '暂时无法读取 GPT 监测状态，可点击刷新重试。';
      }
    }
  }

  setActivity(points: RobotActivityPoint[]): void {
    this.activity = new Map(points.map(point => [point.day, point]));
  }

  openDay(day?: string): void {
    this.selectedDay = day;
    this.selectedVersion = undefined;
    void this.refresh();
  }

  private render(data: RobotGptSnapshot): void {
    this.observer?.disconnect();
    this.calendar.max = data.target;
    this.calendar.value = data.day;
    const target = data.target_status;
    const last = data.latest ? `最近有效报告 ${data.latest.day}，收到于北京时间 ${timeLabel(data.latest.received)}。` : '正在等待首份有效报告。';
    this.status.textContent = `${data.target} 最近完整自然日 · ${states[target.state] ?? target.state}${target.message ? `（${target.message}）` : ''}。${last}`;
    const schedule = data.schedule;
    const scheduleLabels = {enabled:'已启用', active:'当前运行，开机启用待核实', inactive:'未运行', unknown:'暂无法核实服务器定时状态'};
    this.scheduleStatus.textContent = `GPT 全球机器人产业日更 · ${scheduleLabels[schedule?.state ?? 'unknown']} · 每天北京时间 08:15 统计上一完整日${schedule?.next ? ` · 下次 ${timeLabel(schedule.next)}` : ''}`;
    this.recent.replaceChildren(this.recentDays(data));
    const controls = el('div', undefined, 'robot-controls');
    const submitted = button('请求更新所选日期', () => void this.queue(submitted, data.day));
    const feedback = el('span');
    feedback.setAttribute('role', 'status');
    controls.append(submitted, feedback);
    if (data.versions.length) {
      const revisions = el('select');
      revisions.setAttribute('aria-label', '报告版本');
      for (const version of data.versions) {
        const option = el('option', `v${version.revision} · ${coverage[version.state]} · ${timeLabel(version.received)}`);
        option.value = String(version.revision);
        revisions.append(option);
      }
      revisions.value = String(data.revision);
      revisions.onchange = () => {
        this.selectedDay = data.day;
        this.selectedVersion = Number(revisions.value);
        void this.refresh();
      };
      controls.append(revisions);
    }
    this.detail.replaceChildren(controls);
    if (data.day !== data.target || data.status.message) {
      this.detail.append(el('p', `${data.day} · ${states[data.status.state] ?? data.status.state}${data.status.message ? `（${data.status.message}）` : ''}`));
    }
    if (data.selected && data.metrics) this.detail.append(this.report(data));
    else this.detail.append(el('p', '所选日期暂无可查看的报告。'));
    this.detail.append(this.chart(data));
  }

  private recentDays(data: RobotGptSnapshot): HTMLElement {
    const block = el('section');
    block.append(el('h4', '最近三个完整日'));
    const table = el('table', undefined, 'robot-gpt-daily-table');
    const head = table.createTHead().insertRow();
    for (const label of ['日期', '即时 AI 总热度', 'GPT 报道／事件', 'GPT 相对热度']) {
      const cell = el('th', label);
      cell.scope = 'col';
      head.append(cell);
    }
    const points = new Map(data.points.map(point => [point.day, point]));
    const target = Date.parse(`${data.target}T00:00:00Z`);
    const body = table.createTBody();
    for (const offset of [0, 1, 2]) {
      const day = new Date(target - offset * 86_400_000).toISOString().slice(0, 10);
      const point = points.get(day);
      const own = this.activity.get(day);
      const row = body.insertRow();
      const entry = button(day.slice(5), () => this.openDay(day));
      entry.setAttribute('aria-label', `查看 ${day} 的 GPT 日报和出处`);
      entry.setAttribute('aria-pressed', String(day === data.day));
      row.insertCell().append(entry);
      const autonomous = row.insertCell();
      autonomous.textContent = own?.value == null ? '—' : display(own.value, ' 分');
      if (own?.value == null && own?.news_share != null) {
        autonomous.append(el('small', `固定新闻 ${display(own.news_share, '%')}`));
      }
      const evidence = row.insertCell();
      if (point) {
        evidence.append(el('span', `${display(point.news_count)}／${display(point.event_count ?? null)}`));
        if (point.revision) evidence.append(el('small', `第 ${point.revision} 版${point.received ? ` · ${timeLabel(point.received)}入库` : ''}`));
      } else evidence.textContent = '暂无日报';
      const heat = row.insertCell();
      heat.textContent = display(point?.heat ?? null);
      if (point?.heat_reason) heat.title = point.heat_reason;
    }
    block.append(table, el('p', '即时 AI 总热度来自固定新闻和平台快照。GPT 报道与事件数用于补充线索，同一出处可在当日日报里比对。GPT 相对热度需要完整固定样本与历史基线，缺数用横线显示。'));
    return block;
  }

  private async queue(control: HTMLButtonElement, day: string): Promise<void> {
    const feedback = control.nextElementSibling!;
    control.disabled = true;
    try {
      await instantApi.queueRobotGpt(day);
      feedback.textContent = '已登记，等待授权执行器联网检索。';
      this.status.textContent = `${day} 已登记更新请求，可刷新查看执行状态。`;
    } catch (error) {
      feedback.textContent = error instanceof Error ? error.message : '请求失败，请重试。';
    } finally {
      control.disabled = false;
    }
  }

  private report(data: RobotGptSnapshot): HTMLElement {
    const selected = data.selected!;
    const m = data.metrics!;
    const panel = el('div', undefined, 'robot-gpt-report');
    const cards = el('div', undefined, 'robot-cards');
    const values: [string, number | null, string, string | null][] = [
      ['GPT 样本机器人报道', m.news_count, '', m.count_reason], ['剔除未证实后的事件', m.event_count, '', m.count_reason],
      ['GPT 样本关注度', m.share, '%', m.share_reason], ['GPT 热度指数', m.heat.value, '', m.heat.reason],
      ['较昨日关注度', m.day_change.value, '%', m.day_change.reason], ['较七日前关注度', m.week_change.value, '%', m.week_change.reason],
    ];
    for (const [label, value, suffix, reason] of values) {
      const card = el('div', undefined, 'robot-card');
      card.append(el('span', label), el('strong', display(value, suffix)));
      if (reason) card.append(el('small', reason));
      cards.append(card);
    }
    panel.append(el('p', `${data.day} · ${coverage[selected.scope.state]} · ${selected.scope.sample}`), cards,
      el('p', `固定样本分母 ${display(m.sample_count)} · 逐条核对 ${display(m.observed_count)} 条 · ${[...selected.scope.regions, ...selected.scope.languages].join('／') || '范围未提供'}。 ${selected.scope.method}`),
      el('p', selected.scope.confidence));
    if (selected.gaps.length) panel.append(el('p', `数据缺口 · ${selected.gaps.join('。')}`, 'robot-error'));
    if (m.tones) {
      const labels: Record<string, string> = { positive: '正面', neutral: '中性', negative: '负面', unknown: '未判断' };
      panel.append(el('p', Object.entries(labels).map(([key, label]) => `${label} ${m.tones?.[key] ?? 0}`).join(' · ')));
    }
    const rank = el('div');
    for (const [title, rows] of [['细分产业', m.categories], ['企业', m.companies]] as const) {
      if (rows.length) rank.append(el('p', `${title} · ${rows.slice(0, 12).map(([name, count]) => `${name} ${count}`).join('，')}`));
    }
    if (rank.childNodes.length) panel.append(disclosure('样本排行', rank));
    const byId = new Map(selected.sources.map(source => [source.id, source]));
    for (const [kind, label] of [['technology', '技术进展'], ['commercial', '商业化进展'], ['risk', '风险事件'], ['other', '其他产业事件']]) {
      const events = selected.events.filter(event => event.kind === kind);
      if (!events.length) continue;
      const group = el('div');
      for (const event of events) {
        const status: Record<string, string> = { confirmed: 'GPT 核对出处', announced: '已报道或公布', unverified: '待核实' };
        group.append(el('h5', `${event.title} · ${status[event.status]}${data.cross?.events_with_shared_source.includes(event.id) ? ' · 自主采集含同一出处' : ''}`), el('p', event.summary),
          links(event.source_ids.flatMap(id => byId.get(id) ?? [])));
      }
      panel.append(disclosure(`${label}（${events.length}）`, group));
    }
    if (selected.external_stats.length) {
      const group = el('div');
      for (const stat of selected.external_stats) {
        const source = stat.source_id && byId.get(stat.source_id);
        group.append(el('p', `${stat.metric} · ${stat.value === null ? stat.reason : `${display(stat.value)} ${stat.unit}`} · ${stat.scope}`));
        if (source) group.append(links([source]));
      }
      panel.append(disclosure('第三方统计与口径', group));
    }
    if (selected.sources.length) panel.append(disclosure(`追溯报告来源（${selected.sources.length}）`, links(selected.sources)));
    const cross = data.cross;
    if (cross) {
      const block = el('div');
      block.append(el('p', cross.autonomous_observations ? `自主采集当天有 ${cross.autonomous_observations} 条相关观察。按规范化网址核对，报道重合按 1 个来源展示。` : '该日自主采集没有可比的来源记录。'));
      if (cross.truncated) block.append(el('p', '自主采集记录较多，核对覆盖前 10,080 条。', 'robot-error'));
      const entries: [string, number, Link[]][] = [
        ['双方同一来源', cross.shared_urls, cross.shared], ['同标题待核', cross.same_title_candidates, cross.candidates],
        ['GPT 样本独有链接', cross.gpt_only_urls, cross.gpt_only], ['自主采集独有链接', cross.own_only_urls, cross.own_only],
      ];
      for (const [label, count, items] of entries) {
        block.append(items.length ? disclosure(`${label}（${count}，显示 ${items.length} 条）`, links(items)) : el('p', `${label} ${count}`));
      }
      panel.append(disclosure('双渠道交叉验证', block));
    } else if (data.cross_unavailable) {
      panel.append(el('p', '自主采集来源暂不可读，交叉验证等待恢复。', 'robot-error'));
    }
    return panel;
  }

  private chart(data: RobotGptSnapshot): HTMLElement {
    const block = el('div', undefined, 'robot-gpt-chart');
    const tools = el('div', undefined, 'robot-controls');
    for (const [metric, label] of [['heat', 'GPT 独立热度'], ['news_count', 'GPT 样本报道数']] as const) {
      const toggle = button(label, () => {
        this.metric = metric;
        this.render(data);
      });
      toggle.setAttribute('aria-pressed', String(this.metric === metric));
      tools.append(toggle);
    }
    block.append(el('h4', 'GPT 历史趋势'), tools);
    const metric = this.metric;
    const canvas = el('canvas');
    canvas.setAttribute('role', 'img');
    canvas.setAttribute('aria-label', metric === 'heat' ? 'GPT 独立热度历史曲线' : 'GPT 样本报道数量历史曲线');
    const points = data.points.filter(point => point[metric] !== null);
    if (!points.length) {
      block.append(el('p', metric === 'heat' ? '累计 28 个连续同口径完整日后可计算热度。' : '所选范围暂无可追溯的新闻样本。'));
      return block;
    }
    const recent = el('div', undefined, 'robot-controls');
    const dateMs = (day: string) => Date.parse(`${day}T00:00:00Z`);
    const end = dateMs(data.target);
    const start = end - (data.days - 1) * 86_400_000;
    const max = Math.max(metric === 'heat' ? 100 : 1, ...points.map(point => point[metric]!));
    const y = (value: number) => 138 - 115 * value / max;
    const draw = () => {
      const width = canvas.clientWidth;
      if (!width) return;
      const dpr = window.devicePixelRatio || 1;
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(160 * dpr);
      const ctx = canvas.getContext('2d');
      if (!ctx) return;
      ctx.scale(dpr, dpr);
      ctx.strokeStyle = '#a8b7bf';
      ctx.font = '11px sans-serif';
      ctx.fillStyle = '#506476';
      ctx.beginPath();
      const reference = metric === 'heat' ? 100 : 0;
      ctx.moveTo(40, y(reference));
      ctx.lineTo(width - 14, y(reference));
      ctx.stroke();
      ctx.fillText(String(reference), 3, y(reference) + 4);
      ctx.fillText(data.target, Math.max(40, width - 75), 156);
      let previous: DayPoint | undefined;
      let previousX = 0;
      for (const point of points) {
        const value = point[metric]!;
        const x = 42 + (width - 58) * (dateMs(point.day) - start) / Math.max(86_400_000, end - start);
        if (previous && dateMs(point.day) - dateMs(previous.day) === 86_400_000) {
          ctx.strokeStyle = '#166c66';
          ctx.beginPath();
          ctx.moveTo(previousX, y(previous[metric]!));
          ctx.lineTo(x, y(value));
          ctx.stroke();
        }
        ctx.fillStyle = point.state === 'complete' ? '#166c66' : '#9e6207';
        ctx.beginPath();
        ctx.arc(x, y(value), 3.5, 0, Math.PI * 2);
        ctx.fill();
        previous = point;
        previousX = x;
      }
    };
    for (const point of points.slice(-7)) {
      recent.append(button(`${point.day} · ${display(point[metric])}`, () => this.openDay(point.day)));
    }
    block.append(canvas, recent);
    this.observer = new ResizeObserver(draw);
    this.observer.observe(canvas);
    return block;
  }
}
